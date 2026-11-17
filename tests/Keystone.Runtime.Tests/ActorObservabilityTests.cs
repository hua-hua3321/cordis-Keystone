using System.Collections.Concurrent;
using System.Diagnostics;
using System.Diagnostics.Metrics;
using Microsoft.Extensions.Logging;
using Keystone.Core.Contracts;
using Keystone.Runtime.Actors;
using Keystone.Runtime.Context;
using Keystone.Runtime.Persistence;
using Keystone.Runtime.Trace;

namespace Keystone.Runtime.Tests;

/// <summary>
/// P70-T3（ADR-0018）：actor 边界观测三面——结构化日志（进 Debug/出 Information 含耗时）+
/// meter（requests/duration/faults/slow）+ 监督（restarts 计数 + 回调）。
/// MeterListener/日志捕获为进程级全局——本 collection 非并行；断言用唯一 capability 标记
/// 防并行 assembly 串扰。捕获容器一律线程安全（ConcurrentQueue/锁内快照/Interlocked）——
/// 全局 listener 会收到并行 collection 外测试的事件，裸 List 断言曾致并发枚举崩溃（flaky 根因）。
/// </summary>
[Collection("Observability")]
public class ActorObservabilityTests
{
    private const string MarkerCapability = "obs-t3";

    private static TaskResultEnvelope Ok(TaskEnvelope e) => new()
    {
        TaskId = e.TaskId,
        Succeeded = true,
        Type = TaskResultType.Completed,
    };

    private static TaskEnvelope Envelope(string op) => new()
    {
        TaskId = Guid.NewGuid(),
        Capability = MarkerCapability,
        Operation = op,
        PayloadBytes = [],
    };

    // ── meter 面 ──

    [Fact]
    public async Task Request_completion_records_requests_and_duration()
    {
        var requests = new ConcurrentQueue<(string Instrument, double Value)>();
        using var listener = new MeterListener
        {
            InstrumentPublished = (i, l) =>
            {
                if (i.Meter.Name == KeystoneMeter.Name)
                {
                    l.EnableMeasurementEvents(i);
                }
            },
        };
        listener.SetMeasurementEventCallback<double>((i, v, _, _) => requests.Enqueue((i.Name, v)));
        listener.SetMeasurementEventCallback<long>((i, v, _, _) => requests.Enqueue((i.Name, v)));
        listener.Start();

        await using var system = new Proto.ActorSystem();
        var domain = CapabilityDomain.Attach(system, "obs");
        var handle = domain.Spawn("m1", e => Task.FromResult(Ok(e)));
        var result = await domain.RequestAsync(handle, Envelope("count"), CancellationToken.None);

        Assert.True(result.Succeeded);
        Assert.Contains(requests, r => r.Instrument == "keystone.actor.requests" && r.Value == 1);
        Assert.Contains(requests, r => r.Instrument == "keystone.actor.request_duration" && r.Value >= 0);
    }

    [Fact]
    public async Task Slow_request_increments_slow_counter()
    {
        var slows = 0;
        using var listener = new MeterListener
        {
            InstrumentPublished = (i, l) =>
            {
                if (i.Meter.Name == KeystoneMeter.Name)
                {
                    l.EnableMeasurementEvents(i);
                }
            },
        };
        listener.SetMeasurementEventCallback<long>((i, v, _, _) =>
        {
            if (i.Name == "keystone.slow_requests")
            {
                Interlocked.Increment(ref slows);
            }
        });
        listener.Start();

        await using var system = new Proto.ActorSystem();
        var domain = CapabilityDomain.Attach(system, "obs");
        // 域默认慢阈值 5s 太长——Spawn 显式给 10ms，handler 睡 60ms → 必超
        var handle = domain.Spawn(
            "m2",
            async e =>
            {
                await Task.Delay(60, CancellationToken.None);
                return Ok(e);
            },
            slowRequestThreshold: TimeSpan.FromMilliseconds(10));
        await domain.RequestAsync(handle, Envelope("slow"), CancellationToken.None);

        Assert.True(slows >= 1);
    }

    [Fact]
    public async Task Middleware_fault_increments_fault_counter_with_type()
    {
        var faults = new ConcurrentQueue<string>();
        using var listener = new MeterListener
        {
            InstrumentPublished = (i, l) =>
            {
                if (i.Meter.Name == KeystoneMeter.Name && i.Name == "keystone.actor.faults")
                {
                    l.EnableMeasurementEvents(i);
                }
            },
        };
        listener.SetMeasurementEventCallback<long>((_, _, tags, _) =>
            faults.Enqueue(tags.ToArray().FirstOrDefault(t => t.Key == "faultType").Value?.ToString() ?? "?"));
        listener.Start();

        await using var system = new Proto.ActorSystem();
        var domain = CapabilityDomain.Attach(system, "obs");
        var handle = domain.Spawn(
            "m3",
            e => Task.FromResult(Ok(e)),
            [new ThrowingMiddleware()]);
        var result = await domain.RequestAsync(handle, Envelope("fault"), CancellationToken.None);

        Assert.False(result.Succeeded);
        Assert.Contains("pipeline", faults);
    }

    private sealed class ThrowingMiddleware : Keystone.Runtime.Pipeline.IMiddleware
    {
        public string Id => "throwing";

        public int Order => 0;

        public Task InvokeAsync(IPluginContext ctx, Keystone.Runtime.Pipeline.RequestDelegate next)
            => throw new Keystone.Core.Errors.KeystoneException(
                Keystone.Core.Errors.ErrorCode.PipelineExecutionFailed, "boom");
    }

    // ── 监督面 ──

    [Fact]
    public async Task Handler_crash_fires_supervision_callback_and_restart_counter()
    {
        var decisions = new ConcurrentQueue<CapabilityDomain.SupervisionDecision>();
        var restarts = 0;
        using var listener = new MeterListener
        {
            InstrumentPublished = (i, l) =>
            {
                if (i.Meter.Name == KeystoneMeter.Name && i.Name == "keystone.supervision.restarts")
                {
                    l.EnableMeasurementEvents(i);
                }
            },
        };
        listener.SetMeasurementEventCallback<long>((_, _, _, _) => Interlocked.Increment(ref restarts));
        listener.Start();

        await using var system = new Proto.ActorSystem();
        var domain = CapabilityDomain.Attach(
            system, "obs", onSupervision: d => decisions.Enqueue(d));
        var calls = 0;
        var handle = domain.Spawn("m4", e =>
        {
            Interlocked.Increment(ref calls);
            throw new InvalidOperationException("supervised");
#pragma warning disable CS0162 // 不可达返回——lambda 形态需要
            return Task.FromResult(Ok(e));
#pragma warning restore CS0162
        });

        try
        {
            await domain.RequestAsync(handle, Envelope("crash"), CancellationToken.None);
        }
        catch (Exception)
        {
            // P68 语义：handler 崩溃回填失败结果后上抛（监督重启）；此处两种形态都接受
        }

        // 监督在 respond 之后异步发生——轮询等待决策落地（上限 2s）
        var deadline = DateTime.UtcNow + TimeSpan.FromSeconds(2);
        while (decisions.IsEmpty && DateTime.UtcNow < deadline)
        {
            await Task.Delay(20, CancellationToken.None);
        }

        Assert.Contains(decisions, d =>
            d.InstanceName == "m4" &&
            d.Directive == "Restart" &&
            d.Reason.Message == "supervised");
        Assert.True(restarts >= 1);
    }

    // ── span 状态面（P70-T5）──

    [Fact]
    public async Task Failed_request_marks_task_span_error_status()
    {
        var sink = new SpanSink();
        using var listener = sink.Listener;
        ActivitySource.AddActivityListener(listener);

        await using var system = new Proto.ActorSystem();
        var domain = CapabilityDomain.Attach(system, "obs");
        var handle = domain.Spawn("t2-fail", e => Task.FromResult(Ok(e)), [new ThrowingMiddleware()]);
        var result = await domain.RequestAsync(handle, Envelope("fail"), CancellationToken.None);

        Assert.False(result.Succeeded);
        Assert.Contains(sink.Snapshot(), a => a.OperationName == TraceContext.ActivityName
            && a.Status == ActivityStatusCode.Error);
    }

    [Fact]
    public async Task Succeeded_request_leaves_task_span_without_error_status()
    {
        var sink = new SpanSink();
        using var listener = sink.Listener;
        ActivitySource.AddActivityListener(listener);

        await using var system = new Proto.ActorSystem();
        var domain = CapabilityDomain.Attach(system, "obs");
        var handle = domain.Spawn("t2-ok", e => Task.FromResult(Ok(e)));
        var result = await domain.RequestAsync(handle, Envelope("ok"), CancellationToken.None);

        Assert.True(result.Succeeded);
        Assert.Contains(sink.Snapshot(), a => a.OperationName == TraceContext.ActivityName
            && a.Status != ActivityStatusCode.Error);
    }

    /// <summary>线程安全 span 捕获：写入/读取同一把锁，断言侧取锁内快照——全局 listener
    /// 会收到并行测试的 ActivityStopped，裸 List 枚举曾致并发崩溃。</summary>
    private sealed class SpanSink
    {
        private readonly object _gate = new();
        private readonly List<Activity> _spans = [];

        public ActivityListener Listener { get; }

        public SpanSink()
        {
            Listener = new ActivityListener
            {
                ShouldListenTo = s => s.Name == TraceContext.SourceName,
                Sample = (ref ActivityCreationOptions<ActivityContext> _) => ActivitySamplingResult.AllData,
                ActivityStopped = a =>
                {
                    lock (_gate)
                    {
                        _spans.Add(a);
                    }
                },
            };
        }

        public List<Activity> Snapshot()
        {
            lock (_gate)
            {
                return [.. _spans];
            }
        }
    }

    // ── 停止事实面（P70-T5，ADR-0018 L2）──

    [Fact]
    public async Task Actor_stop_emits_actor_stopped_fact()
    {
        var store = new InMemoryEventStore();
        await using var domain = CapabilityDomain.Create("obs");
        var handle = domain.Spawn("t3-stop", e => Task.FromResult(Ok(e)), eventStore: store);
        await domain.RequestAsync(handle, Envelope("ping"), CancellationToken.None);

        await domain.DisposeAsync(); // ShutdownAsync → actors 收 Stopped → 发 ActorStoppedFact

        var hasStopped = false;
        var deadline = DateTime.UtcNow + TimeSpan.FromSeconds(2);
        while (!hasStopped && DateTime.UtcNow < deadline)
        {
            var names = new List<string>();
            await foreach (var fact in store.ReplayAsync(new ReplayQuery(), CancellationToken.None))
            {
                names.Add(fact.EventName ?? string.Empty);
            }

            hasStopped = names.Contains("ActorStoppedFact");
            if (!hasStopped)
            {
                await Task.Delay(20, CancellationToken.None);
            }
        }

        Assert.True(hasStopped, "actor 停止应发射 ActorStoppedFact 入审计流");
    }

    // ── 日志面 ──

    [Fact]
    public async Task Boundary_writes_start_debug_and_completed_information_logs()
    {
        var entries = new ConcurrentQueue<(LogLevel Level, string Message)>();
        var factory = new CapturingLoggerFactory(entries);
        var root = new ContextFacade("root", loggerFactory: factory);

        await using var system = new Proto.ActorSystem();
        var domain = CapabilityDomain.Attach(system, "obs");
        var handle = domain.Spawn("m5", e => Task.FromResult(Ok(e)), parentContext: root);
        var result = await domain.RequestAsync(handle, Envelope("log"), CancellationToken.None);

        Assert.True(result.Succeeded);
        Assert.Contains(entries, e => e.Level == LogLevel.Debug && e.Message.Contains("start: obs-t3/log"));
        Assert.Contains(entries, e => e.Level == LogLevel.Information && e.Message.Contains("completed: succeeded=True"));
    }

    private sealed class CapturingLoggerFactory(ConcurrentQueue<(LogLevel Level, string Message)> entries)
        : ILoggerFactory
    {
        public void Dispose() { }

        public ILogger CreateLogger(string categoryName) => new CapturingLogger(entries);

        public void AddProvider(ILoggerProvider provider) { }

        private sealed class CapturingLogger(ConcurrentQueue<(LogLevel Level, string Message)> entries) : ILogger
        {
            public IDisposable? BeginScope<TState>(TState state) where TState : notnull => null;

            public bool IsEnabled(LogLevel logLevel) => true;

            public void Log<TState>(
                LogLevel logLevel, EventId eventId, TState state, Exception? exception,
                Func<TState, Exception?, string> formatter)
                => entries.Enqueue((logLevel, formatter(state, exception)));
        }
    }
}

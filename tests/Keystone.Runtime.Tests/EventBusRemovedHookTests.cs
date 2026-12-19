using Keystone.Runtime.Events;

namespace Keystone.Runtime.Tests;

/// <summary>
/// P75（ADR-0019 批判性借鉴小项批，借鉴 Cordis rc.4 Hook.removed 快照语义）：
/// 分发快照中已注销的订阅者不再执行（修复前：快照副本含已 Dispose 的 handler 仍会触发）。
/// 对齐 Cordis：普通模式跳过、waterfall 等价跳过该处理器继续链。
/// </summary>
public class EventBusRemovedHookTests
{
    public sealed class Ping
    {
        public string Name { get; init; } = "";
    }

    [Fact]
    public async Task Unsubscribed_during_dispatch_does_not_receive_event()
    {
        var bus = new EventBus();
        var bCalled = false;
        var slots = new IDisposable?[2];

        slots[0] = bus.Subscribe<Ping>(_ => slots[1]?.Dispose()); // A 分发期间注销 B（延迟绑定）
        slots[1] = bus.Subscribe<Ping>(_ => bCalled = true);

        await bus.EmitAsync(new Ping { Name = "x" });

        Assert.False(bCalled, "分发期间被注销的订阅者不应再收到本事件（快照 removed 语义）");
    }

    [Fact]
    public async Task Unsubscribed_before_dispatch_never_receives()
    {
        // 基线：正常注销后再分发——不触达（既有行为保持）
        var bus = new EventBus();
        var called = false;
        var sub = bus.Subscribe<Ping>(_ => called = true);
        sub.Dispose();

        await bus.EmitAsync(new Ping());

        Assert.False(called);
    }

    [Fact]
    public async Task Active_subscribers_unaffected_by_sibling_unsubscribe()
    {
        // 正常路径：A 注销 B 不影响 C——活跃订阅者照常收
        var bus = new EventBus();
        var cCalled = false;
        var slots = new IDisposable?[3];

        slots[0] = bus.Subscribe<Ping>(_ => slots[1]?.Dispose());
        slots[1] = bus.Subscribe<Ping>(_ => { });
        slots[2] = bus.Subscribe<Ping>(_ => cCalled = true);

        await bus.EmitAsync(new Ping());

        Assert.True(cCalled);
    }
}

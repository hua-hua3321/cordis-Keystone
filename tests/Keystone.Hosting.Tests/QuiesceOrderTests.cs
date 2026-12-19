using Keystone.Runtime.Plugins.Loading;
using Keystone.Runtime.Plugins.Manifest;

namespace Keystone.Hosting.Tests;

/// <summary>
/// P74 端到端（ADR-0019）：ShutdownAsync 按依赖拓扑卸载——消费者（inject）dispose 先于
/// 提供者（provides）。源码形态复刻 IntegrationSources（已验证 Active 的 inject 链）。
/// dispose 顺序经文件时间戳记录（两插件源是独立 Roslyn 编译单元/独立 ALC——静态类
/// 不能跨源引用，文件是唯一可靠共享通道）；每测试独立 TAG 目录防并行互扰。
/// </summary>
[Collection("ConfigInjection")]
public class QuiesceOrderTests
{
    private const string Tag = "q74";

    private static readonly string ProviderSource = """
        using System;
        using System.IO;
        using System.Threading.Tasks;
        using System.Collections.Generic;
        using Keystone.Runtime.Context;
        using Keystone.Runtime.Plugins.Lifecycle;

        public sealed class CalcProvider : IPlugin
        {
            public Task InitializeAsync(IPluginContext context, IReadOnlyDictionary<string, object?> config)
            {
                context.Provide("calculator", new CalculatorService());
                return Task.CompletedTask;
            }

            public Task DisposeAsync()
            {
                File.WriteAllText(Path.Combine(Path.GetTempPath(), "q74-provider-q74"), DateTimeOffset.UtcNow.Ticks.ToString());
                return Task.CompletedTask;
            }
        }

        public sealed class CalculatorService
        {
            public double Add(double a, double b) => a + b;
        }
        """;

    private static readonly string ConsumerSource = """
        using System;
        using System.IO;
        using System.Threading.Tasks;
        using System.Collections.Generic;
        using Keystone.Runtime.Context;
        using Keystone.Runtime.Plugins.Lifecycle;

        public sealed class TelemetryConsumer : IPlugin
        {
            public Task InitializeAsync(IPluginContext context, IReadOnlyDictionary<string, object?> config)
            {
                var svc = context.Get<object>("calculator");
                if (svc is null)
                {
                    throw new InvalidOperationException("calculator service not injected");
                }

                return Task.CompletedTask;
            }

            public Task DisposeAsync()
            {
                File.WriteAllText(Path.Combine(Path.GetTempPath(), "q74-consumer-q74"), DateTimeOffset.UtcNow.Ticks.ToString());
                return Task.CompletedTask;
            }
        }
        """;

    private static KeystoneHostOptions Options() => new()
    {
        ManifestProvider = e => e.Id switch
        {
            "calculator" => new PluginManifest("calculator", "1.0.0", "Calculator.cs", ["cordis-runtime"], ["calculator"], []),
            "telemetry" => new PluginManifest("telemetry", "1.0.0", "Telemetry.cs", ["cordis-runtime"], [], ["calculator"]),
            _ => throw new InvalidOperationException($"unknown entry: {e.Id}"),
        },
        SourceProvider = e => e.Id switch
        {
            "calculator" => new PluginSource(e.Id!, ProviderSource),
            "telemetry" => new PluginSource(e.Id!, ConsumerSource),
            _ => throw new InvalidOperationException($"unknown entry: {e.Id}"),
        },
    };

    [Fact]
    public async Task Consumer_disposes_before_provider_on_shutdown()
    {
        var consumerPath = Path.Combine(Path.GetTempPath(), "q74-consumer-q74");
        var providerPath = Path.Combine(Path.GetTempPath(), "q74-provider-q74");
        File.Delete(consumerPath);
        File.Delete(providerPath);

        await using var host = new KeystoneHost(Options());
        await host.StartAsync("""
            - id: calculator
              name: ./plugins/calculator
            - id: telemetry
              name: ./plugins/telemetry
              inject: [calculator]
            """);

        Assert.Equal(Keystone.Runtime.Plugins.Lifecycle.PluginLifecycleState.Active, host.GetPluginState("calculator"));
        Assert.Equal(Keystone.Runtime.Plugins.Lifecycle.PluginLifecycleState.Active, host.GetPluginState("telemetry"));

        await host.ShutdownAsync();

        Assert.True(File.Exists(consumerPath),
            $"telemetry 未被卸载（无 dispose stamp）；uncollected=[{string.Join(",", host.UncollectedPlugins)}]");
        Assert.True(File.Exists(providerPath), "calculator 未被卸载（无 dispose stamp）");

        var consumerTicks = long.Parse(File.ReadAllText(consumerPath), System.Globalization.CultureInfo.InvariantCulture);
        var providerTicks = long.Parse(File.ReadAllText(providerPath), System.Globalization.CultureInfo.InvariantCulture);
        Assert.True(providerTicks > consumerTicks,
            $"提供者应后卸载：consumer ticks={consumerTicks}, provider ticks={providerTicks}");
    }
}

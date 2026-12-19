using Keystone.Core.Errors;
using Keystone.Runtime.Plugins.Loading;
using Keystone.Runtime.Plugins.Manifest;
using Keystone.Runtime.Plugins.Lifecycle;

namespace Keystone.Hosting.Tests;

/// <summary>
/// P76-A2（架构评审采纳项）：启动期依赖图校验与按层启动——
/// ① 环依赖 fail-fast（报环成员，不再等运行时门控超时）；
/// ② 按拓扑层序启动（提供者先 ACTIVE，消费者后加载——门控等待趋零）。
/// 复用 P74 DependencyOrder.Layers（消费方向取反：启动=提供者先）。
/// </summary>
[Collection("ConfigInjection")]
public class StartupTopoTests
{
    private static KeystoneHostOptions Options(string sourceA, string sourceB) => new()
    {
        ManifestProvider = e => e.Id switch
        {
            "consumer" => new PluginManifest("consumer", "1.0.0", "C.cs", ["cordis-runtime"], [], ["svc"]),
            "provider" => new PluginManifest("provider", "1.0.0", "P.cs", ["cordis-runtime"], ["svc"], []),
            _ => throw new InvalidOperationException($"unknown entry: {e.Id}"),
        },
        SourceProvider = e => e.Id switch
        {
            "consumer" => new PluginSource("consumer", sourceA),
            "provider" => new PluginSource("provider", sourceB),
            _ => throw new InvalidOperationException($"unknown entry: {e.Id}"),
        },
    };

    // ── 异常路径：环依赖启动 fail-fast ──

    [Fact]
    public async Task Cyclic_dependency_fails_fast_with_member_names()
    {
        // 两节点互环：a provides sa inject sb；b provides sb inject sa
        //（单条目自 provide+自 inject 是合法形态——FindCycle 正确豁免，不算环）
        var options = new KeystoneHostOptions
        {
            ManifestProvider = e => e.Id switch
            {
                "a" => new PluginManifest("a", "1.0.0", "A.cs", ["cordis-runtime"], ["sa"], ["sb"]),
                "b" => new PluginManifest("b", "1.0.0", "B.cs", ["cordis-runtime"], ["sb"], ["sa"]),
                _ => throw new InvalidOperationException($"unknown entry: {e.Id}"),
            },
            SourceProvider = e => new PluginSource(e.Id!, IntegrationSources.AuditSource),
            FrameworkSettings = new Keystone.Core.KeystoneSettings { DependencyWaitTimeout = TimeSpan.FromSeconds(2) },
        };
        await using var host = new KeystoneHost(options);

        var ex = await Assert.ThrowsAsync<KeystoneException>(
            () => host.StartAsync("- id: a\n  name: ./a\n  inject: [sb]\n- id: b\n  name: ./b\n  inject: [sa]\n"));

        // A2 增值点：环错误带成员路径（修复前泛化 "contains a cycle" 需二次定位）
        Assert.Contains("cyclic service dependency detected", ex.Message, StringComparison.Ordinal);
        Assert.Contains("a → b → a", ex.Message, StringComparison.Ordinal);
    }

    // ── 边界：环中被 disabled 的条目豁免（DC-16 挂起不参与运行）──

    [Fact]
    public async Task Disabled_entry_breaks_cycle_exemption()
    {
        // 同款互环 + b disabled：环图剔除 b → 无环 → 不抛环校验异常。
        // a inject sb 无人提供（b 不加载）→ ManifestValidator.ValidateReachability 既有
        // 启动期校验拒收（缺依赖面——与本批环检测正交），断言其消息即可。
        var options = new KeystoneHostOptions
        {
            ManifestProvider = e => e.Id switch
            {
                "a" => new PluginManifest("a", "1.0.0", "A.cs", ["cordis-runtime"], ["sa"], ["sb"]),
                "b" => new PluginManifest("b", "1.0.0", "B.cs", ["cordis-runtime"], ["sb"], ["sa"]),
                _ => throw new InvalidOperationException($"unknown entry: {e.Id}"),
            },
            SourceProvider = e => new PluginSource(e.Id!, IntegrationSources.AuditSource),
            FrameworkSettings = new Keystone.Core.KeystoneSettings { DependencyWaitTimeout = TimeSpan.FromSeconds(2) },
        };
        await using var host = new KeystoneHost(options);

        var ex = await Assert.ThrowsAsync<KeystoneException>(
            () => host.StartAsync("- id: a\n  name: ./a\n  inject: [sb]\n- id: b\n  name: ./b\n  inject: [sa]\n  disabled: true\n"));

        // 既有 reachability 校验（缺依赖启动期拒绝）——非环错误（环豁免语义的对照面）
        Assert.Contains("not provided by any plugin", ex.Message, StringComparison.Ordinal);
        Assert.DoesNotContain("cycle", ex.Message, StringComparison.Ordinal);
    }

    // ── 正常路径：按层启动（提供者先完成初始化） ──

    [Fact]
    public async Task Provider_initializes_before_consumer()
    {
        var dir = Path.Combine(Path.GetTempPath(), "p76-start");
        Directory.CreateDirectory(dir);
        File.Delete(Path.Combine(dir, "provider"));
        File.Delete(Path.Combine(dir, "consumer"));

        // 消费者 init 时检查提供者 stamp 已存在（提供者先完成初始化的直接证明）
        var providerSource = """
            using System;
            using System.IO;
            using System.Threading.Tasks;
            using System.Collections.Generic;
            using Keystone.Runtime.Context;
            using Keystone.Runtime.Plugins.Lifecycle;

            public sealed class P76Provider : IPlugin
            {
                public Task InitializeAsync(IPluginContext context, IReadOnlyDictionary<string, object?> config)
                {
                    context.Provide("svc", 42);
                    File.WriteAllText(Path.Combine(Path.GetTempPath(), "p76-start", "provider"), "done");
                    return Task.CompletedTask;
                }

                public Task DisposeAsync() => Task.CompletedTask;
            }
            """;
        var consumerSource = """
            using System;
            using System.IO;
            using System.Threading.Tasks;
            using System.Collections.Generic;
            using Keystone.Runtime.Context;
            using Keystone.Runtime.Plugins.Lifecycle;

            public sealed class P76Consumer : IPlugin
            {
                public Task InitializeAsync(IPluginContext context, IReadOnlyDictionary<string, object?> config)
                {
                    // A2 语义证明：消费者初始化时提供者已完成（stamp 在场）
                    var ready = File.Exists(Path.Combine(Path.GetTempPath(), "p76-start", "provider"));
                    File.WriteAllText(Path.Combine(Path.GetTempPath(), "p76-start", "consumer"), ready ? "after-provider" : "before-provider");
                    return Task.CompletedTask;
                }

                public Task DisposeAsync() => Task.CompletedTask;
            }
            """;

        var options = Options(consumerSource, providerSource);
        await using var host = new KeystoneHost(options);
        await host.StartAsync("""
            - id: provider
              name: ./provider
            - id: consumer
              name: ./consumer
              inject: [svc]
            """);

        Assert.Equal(PluginLifecycleState.Active, host.GetPluginState("provider"));
        Assert.Equal(PluginLifecycleState.Active, host.GetPluginState("consumer"));

        var consumerNote = File.ReadAllText(Path.Combine(dir, "consumer"));
        Assert.Equal("after-provider", consumerNote);

        await host.ShutdownAsync();
    }
}

/// <summary>诊断面扩展（P76-A2）：未加载条目安全查询（FAILED/未加载返回状态而非抛错）。</summary>
public static class KeystoneHostDiagnosticsExtensions
{
    public static PluginLifecycleState GetPluginStateSafe(this Keystone.Hosting.KeystoneHost host, string entryId)
    {
        try
        {
            return host.GetPluginState(entryId);
        }
        catch (KeystoneException)
        {
            return PluginLifecycleState.Pending;
        }
    }
}

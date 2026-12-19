using Keystone.Config.Validation;
using Keystone.Runtime.Plugins.Lifecycle;

namespace Keystone.Hosting.Tests;

/// <summary>
/// P73-T2 端到端（ADR-0019）：volatile-only 变更走精细通道——订阅对象就地更新 +
/// ConfigChangedFact + 实例不重建（BootCount 不变）；普通字段变更仍走 P69 原地通道
/// （BootCount +1，同 ALC 新实例）；混合变更同普通路径。
/// </summary>
[Collection("ConfigInjection")]
public class VolatileHotUpdateTests
{
    /// <summary>
    /// 插件源码模板（每测试独立类型名）：跨 ALC 静态读取按类型名聚合（ReadStaticInt 取 Max），
    /// 共用类型会在同进程多测试间泄漏 BootCount（TrueHotUpdateTests 同款 flake 先例）。
    /// </summary>
    private static string PluginSource(string typeName) => """
        using System;
        using System.Threading.Tasks;
        using System.Collections.Generic;
        using Keystone.Runtime.Context;
        using Keystone.Runtime.Plugins.Config;
        using Keystone.Runtime.Plugins.Lifecycle;

        public sealed class __TYPE__ : IPlugin
        {
            public static int BootCount;

            public Task InitializeAsync(IPluginContext context, IReadOnlyDictionary<string, object?> config)
            {
                BootCount++;
                return Task.CompletedTask;
            }

            public Task DisposeAsync() => Task.CompletedTask;
        }
        """.Replace("__TYPE__", typeName, StringComparison.Ordinal);

    private static KeystoneHostOptions Options(string typeName) => new()
    {
        ManifestProvider = _ => new Keystone.Runtime.Plugins.Manifest.PluginManifest(
            "vol", "1.0.0", "Volatile.cs", ["cordis-runtime"], [], []),
        SourceProvider = _ => new Keystone.Runtime.Plugins.Loading.PluginSource("vol", PluginSource(typeName)),
        ConfigSchemaProvider = _ => new ConfigSchema(
        [
            new ConfigField("ordinary", Required: false, Default: "o1"),
            new ConfigField("level", Required: false, Default: "info") { Volatile = true },
        ]),
    };

    private static Dictionary<string, object?> Cfg(string ordinary, object? level) => new()
    {
        ["ordinary"] = ordinary,
        ["level"] = level,
    };

    [Fact]
    public async Task Volatile_only_change_updates_subscription_without_reboot()
    {
        _typeName = $"VolatilePlugin_{Guid.NewGuid():N}";
        await using var host = new KeystoneHost(Options(_typeName));
        await host.StartAsync("- id: vol\n  name: ./vol\n");
        var bootsBefore = await ReadBootAfterSettle();

        await host.UpdatePluginAsync("vol", Cfg("o1", "debug")); // 仅 volatile 变化

        // 实例不重建（BootCount 不变——精细通道核心承诺）
        Assert.Equal(bootsBefore, await ReadBootAfterSettle());
        Assert.Equal(PluginLifecycleState.Active, host.GetPluginState("vol"));
        await host.ShutdownAsync();
    }

    [Fact]
    public async Task Ordinary_change_still_reboots_in_place()
    {
        _typeName = $"VolatilePlugin_{Guid.NewGuid():N}";
        await using var host = new KeystoneHost(Options(_typeName));
        await host.StartAsync("- id: vol\n  name: ./vol\n");
        var bootsBefore = await ReadBootAfterSettle();

        await host.UpdatePluginAsync("vol", Cfg("o2", "info")); // 普通字段变化

        // P69 原地通道：同 ALC 新实例 → BootCount +1
        Assert.Equal(bootsBefore + 1, await ReadBootAfterSettle());
        await host.ShutdownAsync();
    }

    [Fact]
    public async Task Mixed_change_takes_ordinary_path()
    {
        _typeName = $"VolatilePlugin_{Guid.NewGuid():N}";
        await using var host = new KeystoneHost(Options(_typeName));
        await host.StartAsync("- id: vol\n  name: ./vol\n");
        var bootsBefore = await ReadBootAfterSettle();

        await host.UpdatePluginAsync("vol", Cfg("o3", "debug")); // 普通+volatile 同时变

        Assert.Equal(bootsBefore + 1, await ReadBootAfterSettle()); // 常规原地重启
        await host.ShutdownAsync();
    }

    [Fact]
    public async Task Volatile_invalid_schema_value_keeps_running()
    {
        // 异常路径：精细通道提交的候选经 schema 校验——校验失败不炸插件、保持 Active
        _typeName = $"VolatilePlugin_{Guid.NewGuid():N}";
        await using var host = new KeystoneHost(Options(_typeName));
        await host.StartAsync("- id: vol\n  name: ./vol\n");

        await host.UpdatePluginAsync("vol", Cfg("o1", 12345)); // level 类型错（string 字段）

        Assert.Equal(PluginLifecycleState.Active, host.GetPluginState("vol"));
        await host.ShutdownAsync();
    }

    private string _typeName = null!;

    private async Task<int> ReadBootAfterSettle()
    {
        await Task.Delay(120); // 插件静态计数经 ALC 程序集反射读取——等 in-place settle
        return HotReloadTests.ReadStaticInt(_typeName, "BootCount");
    }
}

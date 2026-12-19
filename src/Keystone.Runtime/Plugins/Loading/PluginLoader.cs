using Keystone.Core.Errors;
using Keystone.Runtime.Context;
using Keystone.Runtime.Plugins.Lifecycle;
using Keystone.Runtime.Plugins.Config;
using Keystone.Runtime.Plugins.Manifest;
using Keystone.Runtime.Plugins.Services;

namespace Keystone.Runtime.Plugins.Loading;

/// <summary>
/// 插件加载器（02 §4-§7 管线）：源码 → Roslyn 编译 → 私有 ALC 加载 → 实例化 IPlugin →
/// PluginRuntime 生命周期托管。热重载 = 重编译 → 新 ALC/新 runtime → 旧 quiesce + ALC.Unload
/// （ADR-0005 决策 2 第 ⑤ 步：ALC.Unload 只允许在 quiesce 收敛之后）。
/// </summary>
public sealed class PluginLoader : IAsyncDisposable
{
    private readonly PluginManifest _manifest;
    private readonly IServiceDiscovery _discovery;
    private readonly Func<string, IPluginContext> _contextFactory;

    private PluginAssemblyLoadContext _alc = null!;
    private Type _pluginType = null!; // D-1：已加载程序集内的插件类型（原地通道复用——不重编译）
    private PluginRuntime? _runtime;
    private WeakReference? _unloadedAlc;
    private readonly Lock _disposeLock = new(); // P65 加固：Dispose/Reload 并发互斥
    private bool _disposed;

    private IReadOnlyDictionary<string, object?> _config; // D-1：原地通道可更新（去 readonly）
    private readonly IReadOnlyDictionary<string, string>? _isolateMap;

    /// <summary>P71-T1（框架超时贯穿）：宿主 FrameworkSettings 下传——null = Core 默认（30s/10s）。
    /// 原地热更（UpdateConfigAsync）重建 runtime 时保持同值。</summary>
    private readonly TimeSpan? _quiesceTimeout;
    private readonly TimeSpan? _dependencyTimeout;

    private PluginLoader(
        PluginManifest manifest,
        IServiceDiscovery discovery,
        Func<string, IPluginContext> contextFactory,
        IReadOnlyDictionary<string, object?>? config = null,
        IReadOnlyDictionary<string, string>? isolateMap = null,
        TimeSpan? quiesceTimeout = null,
        TimeSpan? dependencyTimeout = null)
    {
        _manifest = manifest;
        _discovery = discovery;
        _contextFactory = contextFactory;
        _config = config ?? new Dictionary<string, object?>(StringComparer.Ordinal);
        _isolateMap = isolateMap;
        _quiesceTimeout = quiesceTimeout;
        _dependencyTimeout = dependencyTimeout;
    }

    /// <summary>当前插件运行时（ACTIVE 后可用）。</summary>
    public PluginRuntime Runtime => _runtime
        ?? throw new KeystoneException(ErrorCode.LifecycleInvalidState, "plugin runtime is not initialized");

    /// <summary>最近一次卸载的 ALC 弱引用（测试/诊断：回收验证）。</summary>
    public WeakReference? UnloadedAlcReference => _unloadedAlc;

    /// <summary>当前生效配置（P70-T4 观测：热更 span 的 old→new keys 素材——原地更新前的旧键集）。</summary>
    public IReadOnlyDictionary<string, object?> CurrentConfig => _config;

    public static async Task<PluginLoader> CreateAsync(
        PluginSource source,
        PluginManifest manifest,
        IServiceDiscovery discovery,
        Func<string, IPluginContext> contextFactory,
        IReadOnlyDictionary<string, object?>? config = null,
        IReadOnlyDictionary<string, string>? isolateMap = null,
        TimeSpan? quiesceTimeout = null,
        TimeSpan? dependencyTimeout = null)
    {
        ArgumentNullException.ThrowIfNull(source);
        ArgumentNullException.ThrowIfNull(manifest);
        ArgumentNullException.ThrowIfNull(discovery);
        ArgumentNullException.ThrowIfNull(contextFactory);

        var loader = new PluginLoader(
            manifest, discovery, contextFactory, config, isolateMap, quiesceTimeout, dependencyTimeout);
        await loader.LoadSourceAsync(source).ConfigureAwait(false);
        return loader;
    }

    /// <summary>
    /// D-1（19 号审计 LD-6，对齐 fiber.ts update()→restart()）：真热更新——config-only 原地重启。
    /// 同 ALC 内：quiesce 旧 runtime → 新插件实例（同程序集 Activator）→ 新 PluginRuntime（新 config）。
    /// 不重编译、不换 ALC、不触碰源码（源坏时热更不受影响——对齐 Cordis"同代码 restart"语义）。
    /// 结构变/源码变仍走 <see cref="ReloadAsync"/>（冷重启分级不变）。
    /// </summary>
    public async Task UpdateConfigAsync(IReadOnlyDictionary<string, object?> newConfig)
    {
        ArgumentNullException.ThrowIfNull(newConfig);

        lock (_disposeLock)
        {
            if (_disposed)
            {
                throw new KeystoneException(ErrorCode.LifecycleInvalidState, "loader is disposed");
            }
        }

        // 同 StopCore 顺序：effect 收敛 → 插件 dispose → 摘 provides 注册（ALC 保持）
        if (_runtime is not null)
        {
            await _runtime.StopAsync().ConfigureAwait(false);
        }

        _config = newConfig;
        // IL2077/IL2074：插件加载层反射实例化（ADR-0002 例外域——ALC/Roslyn 层刻意排除在 AOT 标准外；
        // 类型来自本 ALC 已加载程序集，宿主裁剪不涉及）
#pragma warning disable IL2077, IL2074
        var plugin = (IPlugin?)Activator.CreateInstance(_pluginType)
#pragma warning restore IL2077, IL2074
            ?? throw new KeystoneException(
                ErrorCode.LifecycleLoadFailed,
                $"plugin '{_manifest.Id}' could not be instantiated in place");
        _runtime = new PluginRuntime(
            _manifest, _ => plugin, _discovery, _contextFactory, _isolateMap, _config, _quiesceTimeout, _dependencyTimeout);
        await _runtime.StartAsync().ConfigureAwait(false);
    }

    /// <summary>
    /// P73（ADR-0019）：volatile 精细通道——仅 volatile 槽位就地提交（订阅对象 Update），
    /// runtime/插件实例完全不重建（对齐 Cordis _commitVolatile "no remount" 承诺）。
    /// 同值由订阅内部静默；无订阅槽位（schema 未声明 volatile）时本方法不应被调用。
    /// </summary>
    public void ApplyVolatileUpdate(IReadOnlyDictionary<string, object?> newResolved)
    {
        ArgumentNullException.ThrowIfNull(newResolved);
        foreach (var (key, value) in _config)
        {
            if (value is IConfigSubscription subscription && newResolved.TryGetValue(key, out var newValue))
            {
                subscription.Update(newValue); // 同值订阅内部静默（equal → no notify）
            }
        }
    }

    /// <summary>热重载：加载新版本（新 ALC + 新 runtime）→ 旧版本 quiesce + ALC.Unload（02 §7）。
    /// P65 加固：与 <see cref="DisposeAsync"/> 互斥——watcher 触发的 reload 与宿主 Shutdown 并发时
    /// 旧实现两侧都过 null 检查 → 双 Unload/已清字段的 NRE。</summary>
    public async Task ReloadAsync(PluginSource source)
    {
        ArgumentNullException.ThrowIfNull(source);

        lock (_disposeLock)
        {
            if (_disposed)
            {
                throw new KeystoneException(ErrorCode.LifecycleInvalidState, "loader is disposed");
            }
        }

        var oldRuntime = _runtime;
        var oldAlc = _alc;

        // DC-6：先卸载旧实例（摘注册释放 provides）再加载新——避免同名注册 rebind 冲突
        if (oldRuntime is not null)
        {
            await oldRuntime.StopAsync().ConfigureAwait(false); // quiesce 1-4 步（effect 收敛 + 插件 dispose + 摘注册）
        }

        await LoadSourceAsync(source).ConfigureAwait(false);

        _unloadedAlc = new WeakReference(oldAlc);
        oldAlc.Unload(); // 第 ⑤ 步：收敛后才 Unload
    }

    public async ValueTask DisposeAsync()
    {
        PluginAssemblyLoadContext? alc;
        PluginRuntime? runtime;
        lock (_disposeLock)
        {
            if (_disposed)
            {
                return; // 幂等（含并发重入：恰一方进入执行体）
            }

            _disposed = true;
            alc = _alc;
            runtime = _runtime;
        }

        if (alc is null)
        {
            return;
        }

        if (runtime is not null)
        {
            await runtime.StopAsync().ConfigureAwait(false);
        }

        _unloadedAlc ??= new WeakReference(alc);
        alc.Unload();
        _alc = null!; // 释放强引用，允许 GC 回收（否则 loader 字段引用阻塞卸载）
    }

    /// <summary>读取插件程序集内 SamplePlugin.Version 常量（反射，加载层允许）。</summary>
    public string GetPluginVersion()
    {
        foreach (var assembly in _alc.Assemblies)
        {
            var type = assembly.GetType("SamplePlugin");
            if (type is null)
            {
                continue;
            }

            return (string?)type.GetField("Version")?.GetValue(null) ?? "unknown";
        }

        return "unknown";
    }

    private async Task LoadSourceAsync(PluginSource source)
    {
        var pe = RoslynCompiler.Compile(source.Id, source.Code, RoslynCompiler.CreateDefaultReferences());

        var alc = new PluginAssemblyLoadContext(source.Id);
        var assembly = alc.LoadPlugin(pe);
        var pluginType = assembly.GetType("SamplePlugin")
            ?? assembly.GetTypes().FirstOrDefault(t => typeof(IPlugin).IsAssignableFrom(t))
            ?? throw new KeystoneException(
                ErrorCode.LifecycleLoadFailed,
                $"plugin '{source.Id}' does not expose an IPlugin implementation");

        _pluginType = pluginType; // D-1：缓存类型供原地通道复用
        var plugin = (IPlugin?)Activator.CreateInstance(pluginType)
            ?? throw new KeystoneException(ErrorCode.LifecycleLoadFailed, $"plugin '{source.Id}' could not be instantiated");

        _alc = alc;
        _runtime = new PluginRuntime(
            _manifest, _ => plugin, _discovery, _contextFactory, _isolateMap, _config, _quiesceTimeout, _dependencyTimeout);
        await _runtime.StartAsync().ConfigureAwait(false);
    }
}

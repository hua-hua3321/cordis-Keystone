using System.Diagnostics;
using Keystone.Config.Entries;
using Microsoft.Extensions.Logging;
using OpenTelemetry;
using OpenTelemetry.Metrics;
using OpenTelemetry.Resources;
using OpenTelemetry.Trace;
using Keystone.Config.Validation;
using Keystone.Core.Errors;
using Keystone.Runtime.Actors;
using Keystone.Runtime.Context;
using Keystone.Runtime.Plugins.Config;
using Keystone.Runtime.Plugins.Lifecycle;
using Keystone.Runtime.Plugins.Loading;
using Keystone.Runtime.Plugins.Manifest;
using Keystone.Runtime.Plugins.Services;
using Keystone.Runtime.Trace;

namespace Keystone.Hosting;

/// <summary>
/// Keystone 宿主（09 管理层）：8 步启动、全局 quiesce、hosting API（CRUD/挂载/状态/配置）、
/// 管理面事件（F9）。插件加载序 = 依赖门控自动拓扑（ADR-0007：PENDING 等待天然排序）。
/// </summary>
public sealed class KeystoneHost : IAsyncDisposable
{
    private readonly KeystoneHostOptions _options;
    private IServiceDiscovery _discovery = null!; // InitializeAsync 内投影 root store（值层唯一事实源）
    private readonly List<HostedPlugin> _plugins = [];
    private readonly List<EntryOptions> _tree = [];
    private readonly List<Func<PatchContextEventArgs, Func<Task>, Task>> _patchContextHandlers = [];
    private readonly HashSet<string> _failedEntries = new(StringComparer.Ordinal);
    private ContextFacade? _rootContext;
    /// <summary>P72-T2：框架配置启动快照（契约：FrameworkSettings 启动后不可变——
    /// 启动后嵌入方修改 options 不影响任何后续加载；null = 未启动，回退活 options）。</summary>
    private Keystone.Core.KeystoneSettings? _frameworkSettingsAtStart;

    private Keystone.Config.Persistence.ConfigFileWriter? _configWriter; // DC-15：CRUD 落盘写回
    private Keystone.Runtime.Persistence.FactRetentionScheduler? _retention; // DC-18：定时 Prune
    private ConfigFileWatcher? _configWatcher; // DC-9：配置文件监听
    private PluginFileWatcher? _pluginWatcher; // CA-2：插件源文件监听
    private volatile bool _applyingConfig; // DC-9：apply 串行化（watcher 首扫与初始化防竞态交错）
    private bool _suppressWriteBack; // CA-15：事务期写回抑制（save=false 路径）
    private Keystone.Runtime.Logging.RingBufferLoggerProvider? _ringBufferLogs; // CA-12：ServiceOptions logger 接线产物（诊断面）
    private Microsoft.Extensions.Logging.ILoggerFactory? _ownedLoggerFactory; // CA-12：自建 factory（Create 静态类型即接口；Shutdown 经此字段 Dispose）
    private CapabilityDomain? _capabilityDomain;
    private OpenTelemetry.Trace.TracerProvider? _tracerProvider; // P70-T2：OTel 导出（ADR-0018 L3）
    private OpenTelemetry.Metrics.MeterProvider? _meterProvider; // P70-T5：OTel 指标导出（ADR-0018 L3）
    private IReadOnlyList<string> _uncollectedPlugins = [];
    private bool _shutdown;

    public KeystoneHost(KeystoneHostOptions options)
    {
        ArgumentNullException.ThrowIfNull(options);
        _options = options;
    }

    /// <summary>条目创建（loader/entry-init，F9）。</summary>
    public event EventHandler<EntryInitEventArgs>? EntryInit;

    /// <summary>条目卸载（loader/partial-dispose，F9）。</summary>
    public event EventHandler<EntryDisposingEventArgs>? EntryDisposing;

    /// <summary>配置写回前（loader/config-update，F9）。</summary>
    public event EventHandler<ConfigUpdateEventArgs>? ConfigUpdate;

    /// <summary>进程重启请求钩子（对齐 exit 信号，F9）。</summary>
    public Func<Task>? ExitRequested { get; set; }

    // ── 启动 / 关闭 ──

    /// <summary>8 步启动（09 §2）：解析条目 → schema 校验 → manifest 校验 → 根 context → 并行加载（门控拓扑）→ 就绪。</summary>
    /// <summary>运行期 patch 应用（CA-5，P61）：解析后、manifest 校验前（对齐 Cordis patch 在 schema 前生效）。</summary>
    private IReadOnlyList<EntryOptions> ApplyConfigPatches(IReadOnlyList<EntryOptions> entries)
        => _options.ConfigPatches is { Count: > 0 } patches
            ? Keystone.Config.Entries.EntryPatcher.Apply(entries, patches)
            : entries;

    /// <summary>文件入口启动（CA-6，P60，对齐 Cordis include Service.init ENOENT+initial 先写再读）：
    /// 要求 ConfigFilePath 已配置——文件不存在且 <see cref="KeystoneHostOptions.InitialEntries"/> 非空 →
    /// 写入 initial 再读；文件已存在 → initial 忽略（现网配置优先）；两者皆无 → 明确报错。</summary>
    public async Task StartFromFileAsync()
    {
        ThrowIfShuttingDown();
        var path = _options.ConfigFilePath
            ?? throw new KeystoneException(ErrorCode.ConfigValidationFailed,
                "ConfigFilePath is not configured — no file to start from");

        if (!File.Exists(path))
        {
            if (_options.InitialEntries is not { Count: > 0 } initial)
            {
                throw new KeystoneException(ErrorCode.ConfigValidationFailed,
                    $"config file not found and no InitialEntries configured: {path}");
            }

            await EnsureConfigWriter().EnsureInitialAsync(initial).ConfigureAwait(false); // 存在则跳过（幂等）
        }

        var yaml = await File.ReadAllTextAsync(path).ConfigureAwait(false);
        await StartAsync(yaml).ConfigureAwait(false);
    }

    /// <summary>ServiceOptions["logger"] → RingBufferLoggerProvider 工厂（CA-12，P60）：
    /// { defaultLevel, capacity, levels: {category→level} }；显式 LoggerFactory 优先时不会被调用。</summary>
    private Microsoft.Extensions.Logging.ILoggerFactory? BuildServiceLoggerFactory()
    {
        if (_options.ServiceOptions is null
            || !_options.ServiceOptions.TryGetValue("logger", out var loggerOptions))
        {
            return null; // 无服务选项 → 保持 NullLoggerFactory 兜底（现状）
        }

        var capacity = loggerOptions.TryGetValue("capacity", out var capacityValue)
            && int.TryParse(capacityValue?.ToString(), System.Globalization.CultureInfo.InvariantCulture, out var parsedCapacity) ? parsedCapacity : 1000;
        var defaultLevel = loggerOptions.TryGetValue("defaultLevel", out var defaultLevelValue)
            && Enum.TryParse<Microsoft.Extensions.Logging.LogLevel>(defaultLevelValue?.ToString(), out var parsedLevel)
            ? parsedLevel
            : (Microsoft.Extensions.Logging.LogLevel?)null;
        var overrides = new Dictionary<string, Microsoft.Extensions.Logging.LogLevel>(StringComparer.Ordinal);
        if (loggerOptions.TryGetValue("levels", out var levelsValue)
            && levelsValue is IReadOnlyDictionary<string, object?> levels)
        {
            foreach (var (category, levelValue) in levels)
            {
                if (Enum.TryParse<Microsoft.Extensions.Logging.LogLevel>(levelValue?.ToString(), out var level))
                {
                    overrides[category] = level;
                }
            }
        }

        _ringBufferLogs = new Keystone.Runtime.Logging.RingBufferLoggerProvider(
            capacity, overrides, sinks: null, defaultLevel);
        _ownedLoggerFactory = LoggerFactory.Create(builder => builder.AddProvider(_ringBufferLogs));
        return _ownedLoggerFactory;
    }

    public Task StartAsync(string configYaml)
    {
        ArgumentNullException.ThrowIfNull(configYaml);
        return StartAsync([configYaml]);
    }

    /// <summary>分层解析（08 §4）：逐层解析（DC-8 插值按层展开）→ 叠加 → 读后 patch（CA-5：校验前）。</summary>
    private IReadOnlyList<Keystone.Config.Entries.EntryOptions> ParseLayeredEntries(IReadOnlyList<string> layerYamls)
    {
        var interpolator = BuildInterpolator();
        var layers = layerYamls
            .Select(layer => Keystone.Config.Entries.EntryParser.Parse(layer, interpolator))
            .ToList();
        return ApplyConfigPatches(Keystone.Config.Entries.EntryTree.ApplyLayers(layers));
    }

    /// <summary>
    /// 分层启动（DC-7，08 §4）：多 YAML 层按序叠加（base → profile → 用户 patch → 运行期 overlay）——
    /// patch 按 id 合并（提供的字段覆盖、未提供保留）、显式 insert 插入、层内重复 id fail-fast；
    /// 每层独立解析（含 DC-8 静态插值），叠加以条目 id 为主键（EntryTree.ApplyLayers）。
    /// </summary>
    public async Task StartAsync(IReadOnlyList<string> layerYamls)
    {
        ArgumentNullException.ThrowIfNull(layerYamls);
        if (layerYamls.Count == 0)
        {
            throw new KeystoneException(ErrorCode.ConfigValidationFailed, "at least one config layer is required");
        }

        _frameworkSettingsAtStart = _options.FrameworkSettings; // P72-T2：框架配置定格（启动后不可变契约）
        ConfigureObservability(); // P70-T2：OTel provider 先于一切——启动期 span 也在导出面

        // 1. 配置层：逐层解析（DC-8 插值按层展开）→ 分层叠加（08 §4）→ 读后 patch（CA-5）
        var entries = ParseLayeredEntries(layerYamls);

        _tree.Clear();
        _tree.AddRange(entries);

        // 2. schema 校验（Parser 已校验条目结构/重复 id）

        // 3. manifest 校验（依赖图可达 + 无环，ADR-0007）——active 叶子
        //    （DC-16：挂起条目不参与运行，其 inject 引用放宽——恢复加载时再校验）
        var manifests = EnumerateActiveLeaves(entries).Select(_options.ManifestProvider).ToList();
        ValidateStartupDependencyGraph(entries, manifests); // P76-A2：环检测带成员路径（前置——替代泛化环错误）
        ManifestValidator.Validate(manifests);

        // 4-5. 根 context（能力域 context 挂其下，03 §1）+ 能力域（01 §2 管理层职责，09 §2）
        // DC-11：根总线携带事实存储——插件 context（子链共享总线）的生命周期事实自动持久化
        // DC-20：根 context 接 LoggerFactory + 域前缀（category = {域}/{插件 ID}，05 §5）
        // CA-12（P60）：未注入 LoggerFactory 且 ServiceOptions["logger"] 存在 → RingBuffer 接线
        // （修复：provider 构造一直支持 overrides/defaultLevel/capacity 但无人接线——NullLogger 兜底绕过）
        var loggerFactory = _options.LoggerFactory ?? BuildServiceLoggerFactory();
        _rootContext = new ContextFacade(
            "root",
            loggerFactory: loggerFactory,
            eventStore: _options.EventStore,
            logCategoryPrefix: _options.EnableCapabilityDomain ? _options.CapabilityDomainName : null);
        _discovery = new InMemoryServiceDiscovery(_rootContext.Services); // 发现层投影（P57-T4）

        if (_options.EnableCapabilityDomain)
        {
            _capabilityDomain = CreateObservabilityWiredDomain();
        }

        // 6-7. 并行加载：依赖门控（PENDING 等待）天然实现拓扑序
        // DC-16：disabled 挂起条目（含父组继承）不参与加载拓扑
        await StartLeavesTopologicallyAsync(entries).ConfigureAwait(false); // P76-A2：环校验 + 按层启动

        // DC-18：事实保留策略 → 定时 Prune（随宿主启停；失败降级续跑）
        if (_options.RetentionPolicy is { } retention && _options.EventStore is { } eventStore)
        {
            _retention = new Keystone.Runtime.Persistence.FactRetentionScheduler(
                eventStore, retention, _options.PruneInterval);
            _retention.Start();
        }

        // 8. 就绪
        _shutdown = false;
    }

    /// <summary>全局 quiesce（09 §4）：逐插件 quiesce（含 ALC 卸载）；幂等。</summary>
    /// <summary>逐插件 quiesce + 总关闭超时 + 未收敛审计（ShutdownAsync 步骤②拆分，MA0051）。</summary>
    /// <summary>
    /// P76-A2：启动期环检测（fail-fast，错误带成员路径——ManifestValidator 的泛化环错误
    /// 不含成员，排错需二次定位）。disabled 条目豁免（DC-16）。缺依赖由
    /// ManifestValidator.ValidateReachability 既有校验覆盖（本方法不重复）。
    /// </summary>
    private void ValidateStartupDependencyGraph(
        IReadOnlyList<EntryOptions> entries, IReadOnlyList<PluginManifest> manifests)
    {
        var providesByEntry = manifests.ToDictionary(
            m => m.Id, m => (IReadOnlyList<string>)m.Provides, StringComparer.Ordinal);
        var startupNodes = EnumerateActiveLeaves(entries)
            .Where(e => providesByEntry.ContainsKey(e.Id!))
            .Select(e => (Id: e.Id!, Inject: e.Inject ?? [], Provides: providesByEntry[e.Id!]))
            .ToList();
        var cycle = DependencyOrder.FindCycle(startupNodes);
        if (cycle.Count > 0)
        {
            throw new KeystoneException(
                ErrorCode.ConfigValidationFailed,
                $"cyclic service dependency detected: {string.Join(" → ", cycle.Append(cycle[0]))}");
        }
    }

    /// <summary>
    /// P76-A2：按层启动——提供者先 ACTIVE、消费者后加载（门控等待趋零）。
    /// disabled 条目豁免（DC-16）。层内并行（原 WhenAll 语义）、层间串行。
    /// </summary>
    private async Task StartLeavesTopologicallyAsync(IReadOnlyList<EntryOptions> entries)
    {
        var activeLeaves = EnumerateActiveLeaves(entries).ToList();
        var startupNodes = activeLeaves
            .Select(e => (Id: e.Id!, Inject: e.Inject ?? [], (IReadOnlyList<string>)ProvidesOf(e)))
            .ToList();

        foreach (var layer in DependencyOrder.Layers(startupNodes))
        {
            var layerTasks = activeLeaves
                .Where(e => layer.Contains(e.Id!, StringComparer.Ordinal))
                .Select(LoadEntryAsync)
                .ToList();
            await Task.WhenAll(layerTasks).ConfigureAwait(false); // 层内并行（原语义），层间串行
        }
    }

    /// <summary>P76-A2：provides 声明读取——组条目/提供方异常不阻断校验（加载面自有错误语义）。</summary>
    private IReadOnlyList<string> ProvidesOf(EntryOptions e)
    {
        // CA1031：ManifestProvider 是嵌入方委托可抛任意异常——校验面降级为无边，加载面自有错误语义
#pragma warning disable CA1031
        try
        {
            return _options.ManifestProvider(e).Provides;
        }
        catch (Exception)
        {
            return [];
        }
#pragma warning restore CA1031
    }

    private async Task<List<string>> QuiesceAllPluginsAsync()
    {
        var uncollected = new List<string>();
        using var cts = new CancellationTokenSource(_options.ShutdownTimeout);

        // P74（ADR-0019）：依赖拓扑分层卸载——消费者（inject）先卸、提供者后卸、同层并行
        //（父服务在子卸载期间保持可用）。层内任一失败照常继续同层其余（尽力卸载）。
        var layers = DependencyOrder.LayersFromTree(_tree, entry =>
        {
            var manifest = _options.ManifestProvider(entry);
            return manifest.Provides;
        });

        foreach (var layer in layers)
        {
            var tasks = layer
                .Select(id => _plugins.FirstOrDefault(
                    p => string.Equals(p.EntryId, id, StringComparison.Ordinal)))
                .OfType<HostedPlugin>()
                .Select(async plugin =>
                {
                    try
                    {
                        await plugin.Loader.DisposeAsync().ConfigureAwait(false);
                    }
                    catch (OperationCanceledException)
                    {
                        uncollected.Add(plugin.EntryId); // 超时未收敛 → 记录（可观测性审计）
                    }
                })
                .ToList();
            try
            {
                await Task.WhenAll(tasks).WaitAsync(cts.Token).ConfigureAwait(false);
            }
            catch (OperationCanceledException)
            {
                // 总超时强制退出：记录全部未收敛插件
                uncollected.AddRange(_plugins.Select(p => p.EntryId));
                return uncollected;
            }
        }

        return uncollected;
    }

    public async Task ShutdownAsync()
    {
        if (_shutdown)
        {
            return;
        }

        // DC-3（09 §4）：① 入口拒绝（后续 CreateEntry/Mount/Reload 直接拒绝）
        _shutdown = true;

        // DC-15：排空写回队列（挂起的 CRUD 变更落盘后再 quiesce）
        try
        {
            await FlushConfigAsync().ConfigureAwait(false);
        }
        catch (KeystoneException)
        {
            // 写回失败（占用/只读）：不阻断关闭（08 §6.3 readonly——报错不崩溃）
        }

        // ② 逐插件 quiesce（ADR-0005 五步闸门），带总关闭超时 + 未收敛审计（09 §4 第 6 步）
        _uncollectedPlugins = [.. await QuiesceAllPluginsAsync().ConfigureAwait(false)];
        _plugins.Clear();
        _tree.Clear();
        _failedEntries.Clear();

        // P2-14（19 号审计 CF-11）：root context 的 effect 无人收敛 → 进程级泄漏
        //（宿主自身经 _rootContext.Effect 注册的资源，ShutdownAsync 收敛）
        if (_rootContext is not null)
        {
            await _rootContext.DisposeEffectsAsync().ConfigureAwait(false);
        }

        // ③ 停能力域监督树（不再重启，防关闭期"复活"，09 §4 第 4 步）
        if (_capabilityDomain is not null)
        {
            await _capabilityDomain.DisposeAsync().ConfigureAwait(false);
            _capabilityDomain = null;
        }

        await DisposeOwnedLoggerFactoryAsync().ConfigureAwait(false); // CA-12：自建 factory（ServiceOptions 产物）
    }

    /// <summary>释放自建 logger factory（CA-12：ServiceOptions 接线产物；嵌入方注入的不归本宿主管）。</summary>
    private async Task DisposeOwnedLoggerFactoryAsync()
    {
        // P2-21（19 号审计 LG-21）：M.E.L 9+ 的 LoggerFactory.Dispose/DisposeAsync 均不再
        // 保证同步传导到 AddProvider 的 provider——自建产物（provider 本体）显式回收
        _ringBufferLogs?.Dispose();

        if (_ownedLoggerFactory is { } factory)
        {
            // 具体 LoggerFactory 实现 IAsyncDisposable（接口面未暴露——模式分派）
            if (factory is IAsyncDisposable asyncDisposable)
            {
                await asyncDisposable.DisposeAsync().ConfigureAwait(false);
            }
            else
            {
                factory.Dispose();
            }

            _ownedLoggerFactory = null;
        }
    }

    /// <summary>关闭超时未收敛的插件（诊断审计，09 §4 第 6 步）。</summary>
    public IReadOnlyList<string> UncollectedPlugins => _uncollectedPlugins;

    private void ThrowIfShuttingDown()
    {
        if (_shutdown)
        {
            throw new KeystoneException(ErrorCode.LifecycleInvalidState, "host is shutting down");
        }
    }

    /// <summary>能力域（01 §2 管理层职责）：跨域请求入口。StartAsync 后可用；未启用时为 null。</summary>
    public CapabilityDomain? GetCapabilityDomain() => _capabilityDomain;

    /// <summary>P70-T2 诊断面：OTel provider 是否建立（Enabled=false 时 false——
    /// 进程内全局 listener 使导出内容不可归因于单宿主，配置生效性以本状态为准）。</summary>
    internal bool TracerProviderBuilt => _tracerProvider is not null;
    internal bool MeterProviderBuilt => _meterProvider is not null; // P70-T5：指标导出管线是否已建
    internal TimeSpan? ConfigWatcherDebounce => _configWatcher?.DebounceDelay; // P71-T2：防抖配置下传探针
    internal TimeSpan? PluginWatcherDebounce => _pluginWatcher?.DebounceDelay;

    /// <summary>
    /// 宿主事件总线（P22，B4 公开事件面）：StartAsync 后可用（root context 共享总线，ID-08）。
    /// 插件订阅经各自 context 注册到同一总线；宿主可经此发布全局事件（观察者插件收到）。
    /// </summary>
    public Keystone.Runtime.Events.IEventBus? Events => _rootContext?.Events;

    private void NotifyConfigUpdate()
        => ConfigUpdate?.Invoke(this, new ConfigUpdateEventArgs(DumpConfig()));

    // ── DC-15：CRUD 落盘写回管线（09 §5/08 §6.3）──

    /// <summary>CRUD 变更防抖写回（ConfigFilePath 未配置 = 纯内存，无写回）。
    /// P2-27（19 号审计 IN-7）：通知在文件判定之前——纯内存模式 CRUD 与 Remove/load 事件面对齐。</summary>
    private void ScheduleWriteBack()
    {
        NotifyConfigUpdate(); // P2-27：无条件通知（纯内存模式同样触发）

        if (_options.ConfigFilePath is null || _suppressWriteBack)
        {
            return; // CA-15：save=false 的事务内子操作不写回（防回环）
        }

        EnsureConfigWriter().ScheduleWrite(DumpConfig());
    }

    /// <summary>冲刷写回队列（测试/嵌入方在关键点确保落盘）。</summary>
    public Task FlushConfigAsync()
        => _configWriter?.FlushAsync() ?? Task.CompletedTask;

    /// <summary>
    /// P70-T4（ADR-0018 L1/L3）：ConfigFileWriter 单例 + OnWriteFailed → writer.failures 计数
    /// （防抖 Timer 丢弃路径失败经事件暴露——显式 FlushAsync/WriteAsync 调用失败仍直接上抛，
    /// 与 P2-24 事件语义一致：计数只覆盖可观测的防抖失败面）。
    /// </summary>
    private Keystone.Config.Persistence.ConfigFileWriter EnsureConfigWriter()
    {
        if (_configWriter is null)
        {
            var writerOptions = _options.ConfigWriter; // P71-T2：写回可调值入配置面
            _configWriter = new Keystone.Config.Persistence.ConfigFileWriter(
                _options.ConfigFilePath!,
                writerOptions.WriteRetryLimit,
                writerOptions.AccessDeniedRetryLimit,
                writerOptions.DebounceDelay,
                writerOptions.RetryBackoffStepMs);
            _configWriter.OnWriteFailed += (_, _) =>
                Keystone.Runtime.Trace.KeystoneMeter.WriterFailures.Add(1);
        }

        return _configWriter;
    }

    // ── Hosting API：条目 CRUD（F5）──

    /// <summary>创建条目（加载插件；返回 id；支持 parent 组 + position 插入位置）。CRUD 返回前插件已就绪（await 收敛）。</summary>
    public async Task<string> CreateEntryAsync(EntryOptions options, string? parent = null, int? position = null)
    {
        ThrowIfShuttingDown();
        ArgumentNullException.ThrowIfNull(options);

        var id = options.Id ?? Guid.NewGuid().ToString("N");
        if (FindEntry(_tree, id) is not null)
        {
            throw new KeystoneException(ErrorCode.ConfigValidationFailed, $"duplicate entry id: {id}");
        }

        var entry = options with { Id = id };
        InsertEntry(_tree, entry, parent, position);
        if (entry.IsGroup)
        {
            // CA-10（P58）：运行期建组 → 逐叶加载（不再是空壳组）；挂起继承 DC-16——
            // EnumerateActiveLeaves([entry]) 含组自身 disabled 检查（disabled 组整树不加载）
            foreach (var child in EnumerateActiveLeaves([entry]))
            {
                await LoadEntryAsync(child).ConfigureAwait(false); // 失败隔离语义沿用（叶 FAILED 不阻断兄弟）
            }

            EntryInit?.Invoke(this, new EntryInitEventArgs(entry)); // 组条目无加载，显式触发
        }
        else
        {
            await LoadEntryAsync(entry).ConfigureAwait(false); // 叶子：LoadEntryAsync 触发
        }

        ScheduleWriteBack();
        return id;
    }

    /// <summary>删除条目（卸载插件 + 从树移除）。组条目 = 逆序逐叶级联卸载（CA-10，P58）。</summary>
    public async Task RemoveEntryAsync(string id)
    {
        ArgumentException.ThrowIfNullOrWhiteSpace(id);

        // 树内条目：组 → 级联卸载；树外托管插件（H2 MountAsync 不进树）→ 直接卸载（宽容语义保持）
        if (FindEntry(_tree, id) is { IsGroup: true } entry)
        {
            // CA-10（P58）：删组 = 整子树卸载——逆序（后声明先卸，对齐 Cordis group remove 逐子卸载序）。
            // 修复前只删树不卸插件 → 整组孤儿续跑（仅 ApplyConfigAsync 路径被 diff 扁平化间接弥补）
            foreach (var leaf in EnumerateLeaves(entry.Group!).Reverse())
            {
                await DisposeHostedAsync(leaf.Id!).ConfigureAwait(false);
            }
        }
        else
        {
            await DisposeHostedAsync(id).ConfigureAwait(false);
        }

        RemoveFromTree(_tree, id);
        NotifyConfigUpdate();
        ScheduleWriteBack();
    }

    /// <summary>卸载已托管插件（EntryDisposing → loader.DisposeAsync → 移除托管记录）；未托管 = 无操作。</summary>
    private async Task DisposeHostedAsync(string id)
    {
        var hosted = _plugins.FirstOrDefault(p => string.Equals(p.EntryId, id, StringComparison.Ordinal));
        if (hosted is null)
        {
            return;
        }

        EntryDisposing?.Invoke(this, new EntryDisposingEventArgs(id, active: true));
        await hosted.Loader.DisposeAsync().ConfigureAwait(false);
        _plugins.Remove(hosted);
    }

    /// <summary>跨组移动/排序（失败回滚：先校验目标组存在，再移动；position 指定插入位置）。
    /// 纯树操作：插件不重载不迁移——成员 context 链与 realm 谱系不变（CA-10 注明与 Cordis 差异：
    /// Cordis 组移动重挂 fiber；Keystone 组只承载声明谱系，运行时拓扑不受移动影响）。</summary>
    public Task MoveEntryAsync(string id, string? newParent, int? position = null)
    {
        ArgumentException.ThrowIfNullOrWhiteSpace(id);

        var entry = FindEntry(_tree, id)
            ?? throw new KeystoneException(ErrorCode.ConfigValidationFailed, $"entry not found: {id}");

        if (newParent is not null && FindEntry(_tree, newParent) is not { } parent)
        {
            throw new KeystoneException(ErrorCode.ConfigValidationFailed, $"parent group not found: {newParent}");
        }

        var (sourceParent, sourceIndex) = LocateEntry(_tree, id); // P2-8：原位记账
        RemoveFromTree(_tree, id);
        try
        {
            InsertEntry(_tree, entry, newParent, position);
        }
        catch (Exception)
        {
            // P2-8（19 号审计 LD-18c，修复"回滚到根"）：回插原组原下标——与报错语义一致
            InsertEntry(_tree, entry, sourceParent, sourceIndex >= 0 ? sourceIndex : null);
            throw;
        }

        ScheduleWriteBack();
        return Task.CompletedTask;
    }

    /// <summary>
    /// D-3（19 号审计 LD-8，对齐 tree.ts:114-124）：<see cref="UpdateEntryAsync"/> 的显式根哨兵——
    /// parent 传此值 = 移到根；缺省（null）= 保持现父不动（修复前缺省被挪根）。
    /// </summary>
    public const string RootParent = "";

    /// <summary>嵌套 id 解析（`:` 分隔跨子树任意深度，P2-6 对齐 tree.ts:76-87 逐段下钻）。</summary>
    public EntryOptions ResolveEntry(string id)
    {
        ArgumentException.ThrowIfNullOrWhiteSpace(id);

        var segments = id.Split(':');
        var current = FindEntry(_tree, segments[0])
            ?? throw new KeystoneException(ErrorCode.ConfigValidationFailed, $"entry not found: {id}");
        for (var depth = 1; depth < segments.Length; depth++)
        {
            current = FindEntry(current.Group ?? [], segments[depth])
                ?? throw new KeystoneException(ErrorCode.ConfigValidationFailed, $"entry not found: {id}");
        }

        return current;
    }

    /// <summary>框架配置生效值（P72-T2：启动快照优先；未启动回退活 options）。</summary>
    private Keystone.Core.KeystoneSettings FrameworkSettingsEffective
        => _frameworkSettingsAtStart ?? _options.FrameworkSettings;

    /// <summary>当前生效配置树（对齐 harness --dump-config）。</summary>
    public IReadOnlyList<EntryOptions> DumpConfig() => [.. _tree];

    /// <summary>插件状态查询（PENDING/ACTIVE/FAILED...）。</summary>
    public PluginLifecycleState GetPluginState(string entryId)
    {
        if (_failedEntries.Contains(entryId))
        {
            return PluginLifecycleState.Failed; // G-C1：配置校验失败 → FAILED（隔离语义）
        }

        var hosted = _plugins.FirstOrDefault(p => string.Equals(p.EntryId, entryId, StringComparison.Ordinal))
            ?? throw new KeystoneException(ErrorCode.GatingServiceNotFound, $"plugin not loaded: {entryId}");
        return hosted.Loader.Runtime.State;
    }

    /// <summary>环形缓冲日志 provider（CA-12：ServiceOptions["logger"] 接线产物；未接线 = null）。
    /// 诊断入口：<see cref="Keystone.Runtime.Logging.RingBufferLoggerProvider.GetSnapshot"/>。</summary>
    public Keystone.Runtime.Logging.RingBufferLoggerProvider? RingBufferLogs => _ringBufferLogs;

    // ── H2 编程式挂载 ──

    /// <summary>编程式挂载（H2 端到端）：挂载 → 门控 → 运行；经 RemoveEntryAsync 卸载。</summary>
    public async Task MountAsync(PluginSource source, PluginManifest manifest)
    {
        ThrowIfShuttingDown();
        ArgumentNullException.ThrowIfNull(source);
        ArgumentNullException.ThrowIfNull(manifest);

        var loader = await PluginLoader.CreateAsync(
            source, manifest, _discovery, id => new ContextFacade(id, _rootContext),
            quiesceTimeout: FrameworkSettingsEffective.QuiesceTimeout,
            dependencyTimeout: FrameworkSettingsEffective.DependencyWaitTimeout).ConfigureAwait(false);
        _plugins.Add(new HostedPlugin(manifest.Id, loader));
        EntryInit?.Invoke(this, new EntryInitEventArgs(new EntryOptions { Id = manifest.Id, Name = source.Id }));
    }

    // ── 热更新（G-C8，09 §5 ReloadPlugin/UpdatePlugin 承诺）──

    /// <summary>
    /// 插件冷重启（G-C8）：重新编译源码 + 换新 loader（新 ALC + 新 runtime）→ 旧 quiesce + ALC.Unload。
    /// 对齐 08 §6.1 "name/inject/group 变 → 冷重启"分级。
    /// </summary>
    public async Task ReloadPluginAsync(string id)
    {
        ThrowIfShuttingDown();
        ArgumentException.ThrowIfNullOrWhiteSpace(id);

        var entry = FindEntry(_tree, id)
            ?? throw new KeystoneException(ErrorCode.ConfigValidationFailed, $"entry not found: {id}");
        var manifest = _options.ManifestProvider(entry);
        // CA-2（P62）：冷重启重取源（获取端抽象优先——文件形态读到最新代码；静态 SourceProvider 兜底）
        var source = _options.PluginSource is { } pluginSource
            ? await pluginSource.FetchAsync(manifest).ConfigureAwait(false)
            : _options.SourceProvider(entry);
        var config = await ResolvePluginConfigAsync(entry).ConfigureAwait(false);

        // DC-6：先卸载旧实例（Unregister 释放 provides 注册）再启动新——避免同名注册冲突
        // （原顺序先启动新会因 Register rebind 报错或误删新注册）
        var hosted = _plugins.FirstOrDefault(p => string.Equals(p.EntryId, id, StringComparison.Ordinal));
        if (hosted is not null)
        {
            await hosted.Loader.DisposeAsync().ConfigureAwait(false);
            _plugins.Remove(hosted);
        }

        var isolateMap = BuildIsolateMap(id);
        var loader = await PluginLoader.CreateAsync(
            source, manifest, _discovery, ctxId => new ContextFacade(ctxId, _rootContext, isolateMap: isolateMap), config, isolateMap,
            quiesceTimeout: FrameworkSettingsEffective.QuiesceTimeout,
            dependencyTimeout: FrameworkSettingsEffective.DependencyWaitTimeout).ConfigureAwait(false);

        _plugins.Add(new HostedPlugin(id, loader));
        // P70-T4（ADR-0018 L1）：冷重启计数（重编译 + 换 ALC 通道）
        KeystoneMeter.HotUpdateOperations.Add(1, [new(TraceContext.ChannelTag, "cold")]);
        EntryInit?.Invoke(this, new EntryInitEventArgs(entry));
        NotifyConfigUpdate();
    }

    /// <summary>
    /// 插件配置热更新（G-C8）：更新条目 config → PatchContext 瀑布（可否决）→ 重载。
    /// 对齐 08 §6.1 "仅 config 变 → 热更新"分级 + ADR-0005 决策 3。
    /// </summary>
    public async Task UpdatePluginAsync(string id, object? newConfig, bool save = true)
    {
        ThrowIfShuttingDown();
        ArgumentException.ThrowIfNullOrWhiteSpace(id);

        var entry = FindEntry(_tree, id)
            ?? throw new KeystoneException(ErrorCode.ConfigValidationFailed, $"entry not found: {id}");
        var updated = entry with { Config = newConfig };

        // P73（ADR-0019）：volatile-only 判定——新旧 resolved（raw 值维度）在普通有效值上
        // 相等时走精细通道（订阅就地提交，实例不重建）；否则常规 D-1 原地通道
        var schema = _options.ConfigSchemaProvider(entry);
        IReadOnlyDictionary<string, object?>? oldRaw;
        IReadOnlyDictionary<string, object?>? newRaw;
        var volatileOnly = false;
        try
        {
            oldRaw = await ResolvePluginConfigRawAsync(entry).ConfigureAwait(false);
            newRaw = await ResolvePluginConfigRawAsync(updated).ConfigureAwait(false);
            // 启动无显式 config 时旧侧 = schema 全缺省视图（缺省按 default 参与比较——P73-T1 语义）
            if (oldRaw is null && schema is not null)
            {
                oldRaw = schema.ApplyDefaults(new Dictionary<string, object?>(StringComparer.Ordinal))
                    as IReadOnlyDictionary<string, object?>;
            }

            volatileOnly = schema is not null
                && oldRaw is not null
                && newRaw is not null
                && schema.EqualExceptVolatile(oldRaw, newRaw);
        }
        catch (KeystoneException)
        {
            // 旧 config 非法（FAILED 条目——P72 re-arm 场景）：必然有实质变更，走常规通道。
            // 判定失败绝不致命——修复非法配置正是 UpdatePluginAsync 的本职（解析留给 apply 阶段）。
            oldRaw = null;
            newRaw = null;
            volatileOnly = false;
        }

        // 瀑布可否决（F9 PatchContext：不调 apply 即否决）
        await PatchContextAsync(updated, async () =>
        {
            ReplaceEntry(_tree, updated);
            if (volatileOnly)
            {
                ApplyVolatileChannel(id, oldRaw!, newRaw!); // P73：精细通道（订阅就地提交，不重建）
            }
            else
            {
                await UpdatePluginInPlaceAsync(id).ConfigureAwait(false); // D-1：真热更新（同 ALC 原地）
            }

            if (save)
            {
                ScheduleWriteBack(); // 应用成功才落盘（否决不写；CA-15 save=false 内存态不落盘）
            }
        }).ConfigureAwait(false);
    }

    /// <summary>P73（ADR-0019）：volatile 精细通道应用——订阅就地提交 + ConfigChangedFact（审计面）。
    /// 未托管条目树已更新（加载时取新 config），与原通道同语义。</summary>
    private void ApplyVolatileChannel(
        string id, IReadOnlyDictionary<string, object?> oldRaw, IReadOnlyDictionary<string, object?> newRaw)
    {
        var hosted = _plugins.FirstOrDefault(p => string.Equals(p.EntryId, id, StringComparison.Ordinal));
        if (hosted is null)
        {
            return;
        }

        var changedKeys = new List<string>();
        foreach (var (key, value) in newRaw)
        {
            if (oldRaw.TryGetValue(key, out var old) && !Equals(old, value))
            {
                changedKeys.Add(key);
            }
        }

        hosted.Loader.ApplyVolatileUpdate(newRaw);
        // DC-11：volatile 变更事实——fire-and-forget（尽力写，不阻塞提交链）
        if (_rootContext is not null && changedKeys.Count > 0)
        {
            _rootContext.EmitFireAndForget(new Keystone.Runtime.Events.ConfigChangedFact(id, changedKeys));
        }
    }

    /// <summary>
    /// D-1（19 号审计 LD-6）：config-only 原地重启——同 ALC 新实例（不重编译/不换 ALC/不碰源码）。
    /// 未托管条目：disabled（自身/祖先挂起）只改树不动运行时；从未托管成功的存活条目
    ///（启动期校验/编译失败）重试全量加载（P72-T1，对齐 Cordis update() 非 ACTIVE re-arm）。
    /// </summary>
    private async Task UpdatePluginInPlaceAsync(string id)
    {
        var entry = FindEntry(_tree, id)
            ?? throw new KeystoneException(ErrorCode.ConfigValidationFailed, $"entry not found: {id}");
        var hosted = _plugins.FirstOrDefault(p => string.Equals(p.EntryId, id, StringComparison.Ordinal));
        if (hosted is null)
        {
            // P72-T1（对齐 fiber.ts:726-733 update() 非 ACTIVE 路径）：从未托管成功的条目
            //（启动期校验失败/编译失败）收到新配置 → 全量重试加载（Cordis re-arm：清错误重新激活）；
            // disabled（自身或祖先挂起）保持只改树不动运行时——挂起语义优先
            if (entry.Disabled != true && !IsAnyAncestorDisabled(id))
            {
                await LoadEntryAsync(entry).ConfigureAwait(false);
            }

            return;
        }

        var config = await ResolvePluginConfigAsync(entry).ConfigureAwait(false)
            ?? new Dictionary<string, object?>(StringComparer.Ordinal); // null config = 空配置（与启动路径同语义）

        // P70-T4（ADR-0018 L1）：真热更新 span（old→new keys）+ hot 通道计数——D-1 原地通道专用
        using var activity = StartHostSpan(TraceContext.HotUpdateActivityName);
        activity.SetTag(TraceContext.EntryIdTag, id);
        activity.SetTag(TraceContext.OldKeysTag, JoinKeys(hosted.Loader.CurrentConfig));
        activity.SetTag(TraceContext.NewKeysTag, JoinKeys(config));
        await hosted.Loader.UpdateConfigAsync(config).ConfigureAwait(false);
        KeystoneMeter.HotUpdateOperations.Add(1, [new(TraceContext.ChannelTag, "hot")]);
    }

    /// <summary>组合更新（CA-4，P59，对齐 Cordis tree.update）：一次调用改选项 + 跨组移动 + position。
    /// 判定：结构键（name/inject/isolate）与 parent 均不变 → 热路径（PatchContext 瀑布 + 热更新）；
    /// 结构变或跨组 → 冷路径（冷重启）。移动记账 (源组, 原下标)——任一步失败回插原位置
    /// （修复 MoveEntryAsync 回滚只回根的偏差）。</summary>
    public async Task UpdateEntryAsync(string id, Keystone.Config.Entries.EntryOptions options, string? parent = null, int? position = null)
    {
        ThrowIfShuttingDown();
        ArgumentException.ThrowIfNullOrWhiteSpace(id);
        ArgumentNullException.ThrowIfNull(options);

        var current = FindEntry(_tree, id)
            ?? throw new KeystoneException(ErrorCode.ConfigValidationFailed, $"entry not found: {id}");

        // D-3（对齐 tree.ts:114-124）：缺省 = 保持现父；显式 RootParent("") = 根；否则校验目标组
        var (sourceParent, sourceIndex) = LocateEntry(_tree, id);
        var effectiveParent = parent is null
            ? sourceParent
            : string.Equals(parent, RootParent, StringComparison.Ordinal) ? null : parent;
        if (effectiveParent is not null && FindEntry(_tree, effectiveParent) is not { } parentEntry)
        {
            throw new KeystoneException(ErrorCode.ConfigValidationFailed, $"parent group not found: {effectiveParent}");
        }

        // D-2（对齐 entry.ts:146-154 patch 语义）：逐字段合并——提供的覆盖、缺省保留
        //（修复前整条目替换：未传 Name/Inject/Isolate 被清空 → 结构键误判变化走冷路径）
        var updated = MergeEntryFields(current, options with { Id = id });
        var structuralChanged = !string.Equals(StructuralKeyOf(current), StructuralKeyOf(updated), StringComparison.Ordinal);
        var parentChanged = !string.Equals(sourceParent, effectiveParent, StringComparison.Ordinal);

        // 移动记账：(源父 id, 原下标)——失败回插精确原位
        var moved = false;
        if (parentChanged)
        {
            RemoveFromTree(_tree, id);
            try
            {
                InsertEntry(_tree, updated, effectiveParent, position);
                moved = true;
            }
            catch (Exception)
            {
                InsertEntry(_tree, current, sourceParent, sourceIndex); // 回插原位置（非根）
                throw;
            }
        }

        var runtimeTorn = false; // D-4：reload 是否已"先卸旧"（DC-6）——失败时运行体已失需复原
        try
        {
            await ApplyEntryUpdateAsync(id, updated, structuralChanged || parentChanged, torn => runtimeTorn = torn)
                .ConfigureAwait(false);
            ScheduleWriteBack();
        }
        catch (Exception)
        {
            RestoreEntry(id, current, moved, sourceParent, sourceIndex);
            if (runtimeTorn)
            {
                await RestoreRuntimeAsync(id).ConfigureAwait(false);
            }

            throw;
        }
    }

    /// <summary>
    /// D-2（19 号审计 LD-7，对齐 entry.ts:146-154）：逐字段合并——提供的覆盖、缺省保留。
    /// Config 提供即整体替换（空 dict = 显式清空出口）；Name/Disabled null 保留；
    /// Inject/Isolate 空集合保留（引用集合无法区分"缺省"与"清空"——清空走 Config 同理显式传值）。
    /// </summary>
    private static Keystone.Config.Entries.EntryOptions MergeEntryFields(
        Keystone.Config.Entries.EntryOptions current, Keystone.Config.Entries.EntryOptions patch)
        => current with
        {
            Name = patch.Name ?? current.Name,
            Config = patch.Config ?? current.Config,
            Disabled = patch.Disabled ?? current.Disabled,
            Inject = patch.Inject.Count > 0 ? patch.Inject : current.Inject,
            Isolate = patch.Isolate.Count > 0 ? patch.Isolate : current.Isolate,
            Group = patch.Group ?? current.Group,
        };

    /// <summary>D-4（19 号审计 LD-9，对齐 entry.ts:232-243）：失败用旧条目重启插件
    /// （修复前只复原树不复原运行时 → 失败后插件处于已卸载态）。树已复原，尽力而为——
    /// 复原失败不上抛（原异常为准，树态是唯一承诺）。</summary>
    private async Task RestoreRuntimeAsync(string id)
    {
        // CA1031：兜底复原尽力而为——插件可抛任意异常，吞掉以保原异常上抛
#pragma warning disable CA1031
        try
        {
            // D-1：loader 仍在 → 原地复原（不碰源码——失败场景源可能正是坏的）；
            // 冷路径失败已拆卸 loader → 冷重启（树已复原，旧条目源可编译）
            var hosted = _plugins.FirstOrDefault(p => string.Equals(p.EntryId, id, StringComparison.Ordinal));
            if (hosted is not null)
            {
                await UpdatePluginInPlaceAsync(id).ConfigureAwait(false);
            }
            else
            {
                await ReloadPluginAsync(id).ConfigureAwait(false);
            }
        }
        catch (Exception)
        {
        }
#pragma warning restore CA1031
    }

    /// <summary>热/冷路径执行（CA-4）：结构变或跨组 → 冷重启；否则 PatchContext 瀑布热更新。
    /// torn 回调：即将"先卸旧"（DC-6）时置真——调用方失败路径据此复原运行时（D-4）。</summary>
    private async Task ApplyEntryUpdateAsync(
        string id, Keystone.Config.Entries.EntryOptions updated, bool coldPath, Action<bool> torn)
    {
        if (coldPath)
        {
            ReplaceEntry(_tree, updated);
            PluginReloading?.Invoke(this, new PluginReloadingEventArgs(id));
            torn(true);
            await ReloadPluginAsync(id).ConfigureAwait(false);
            return;
        }

        await PatchContextAsync(updated, async () =>
        {
            ReplaceEntry(_tree, updated);
            torn(true);
            await UpdatePluginInPlaceAsync(id).ConfigureAwait(false); // D-1：热分支原地通道
        }).ConfigureAwait(false);
    }

    /// <summary>失败复原（CA-4）：已移动 → 移回原位再回旧值；未移动 → 原地回旧值。</summary>
    private void RestoreEntry(string id, Keystone.Config.Entries.EntryOptions current, bool moved, string? sourceParent, int sourceIndex)
    {
        if (moved)
        {
            RemoveFromTree(_tree, id);
            InsertEntry(_tree, current, sourceParent, sourceIndex);
        }
        else
        {
            ReplaceEntry(_tree, current);
        }
    }

    /// <summary>
    /// 条目结构键（P2-5 统一：与 ConfigDiffer.StructuralKey 同语义——父/name/inject/生效 isolate/形状；
    /// 修复前缺 isolate → isolate 变更误走热路径）。生效域按当前树谱系 + 候选条目自身声明解析
    ///（updated 未落树前的等价视角：祖先链取树上现值，自身用候选值）。
    /// </summary>
    private string StructuralKeyOf(Keystone.Config.Entries.EntryOptions e)
    {
        var path = FindEntryPath(_tree, e.Id!) ?? [];
        var map = new Dictionary<string, string>(StringComparer.Ordinal);
        for (var i = 0; i < path.Count - 1; i++)
        {
            Keystone.Config.Entries.IsolateMapResolver.Apply(path[i], map); // 祖先链（树上现值）
        }

        Keystone.Config.Entries.IsolateMapResolver.Apply(e, map); // 自身（候选值）
        var parent = path.Count >= 2 ? path[^2].Id : null;
        return $"{parent}|{e.Name}|{string.Join(",", e.Inject)}|"
            + string.Join(",", map.OrderBy(kv => kv.Key, StringComparer.Ordinal).Select(kv => $"{kv.Key}={kv.Value}"))
            + (e.IsGroup ? "|group" : "|leaf");
    }

    /// <summary>定位条目 (父组 id, 组内下标)；根级 = (null, 根下标)；未找到 = (null, -1)。</summary>
    private static (string? Parent, int Index) LocateEntry(IReadOnlyList<Keystone.Config.Entries.EntryOptions> entries, string id, string? parent = null)
    {
        for (var i = 0; i < entries.Count; i++)
        {
            if (string.Equals(entries[i].Id, id, StringComparison.Ordinal))
            {
                return (parent, i);
            }

            if (entries[i].Group is { } children)
            {
                var nested = LocateEntry(children, id, entries[i].Id);
                if (nested.Index != -1)
                {
                    return nested;
                }
            }
        }

        return (null, -1);
    }

    // ── DC-9：文件变更 → 重载 → diff → 逐条目更新（08 §6 触发管线）──

    /// <summary>配置重载完成（diff 后；负载 = 变更条目 id 集）。</summary>
    public event EventHandler<ConfigReloadedEventArgs>? ConfigReloaded;

    /// <summary>条目热更新前（仅 config 变路径，08 §6.1）。</summary>
    public event EventHandler<PluginUpdatingEventArgs>? PluginUpdating;

    /// <summary>条目冷重启前（name/inject/isolate 变路径，08 §6.1）。</summary>
    public event EventHandler<PluginReloadingEventArgs>? PluginReloading;

    /// <summary>
    /// 应用新配置树（DC-9，08 §6 管线）：diff（按条目 id）→ 按 §6.1 分级逐条目执行——
    /// 新增 → 加载；移除 → 卸载；仅 config 变 → 热更新（UpdatePluginAsync，瀑布可否决）；
    /// name/inject/isolate 变 → 冷重启（ReloadPluginAsync）；disabled 翻转 → 挂起/恢复
    /// （SetEntryDisabledAsync）。应用后写回落盘（事务性刷新语义：新树 = 真源）。
    /// </summary>
    public async Task ApplyConfigAsync(IReadOnlyList<EntryOptions> newTree, bool save = true)
    {
        ArgumentNullException.ThrowIfNull(newTree);

        while (_applyingConfig)
        {
            await Task.Delay(10).ConfigureAwait(false); // apply 串行化（08 §6.3）
        }

        _applyingConfig = true;
        try
        {
            var diff = ConfigDiffer.Diff([.. _tree], newTree);
            if (diff.IsEmpty)
            {
                return; // deepEqual 相等即跳过（08 §6.1）
            }

            using var activity = StartHostSpan(TraceContext.ConfigApplyActivityName);
            activity.SetTag(TraceContext.EntriesTag, diff.ChangedIds.Count);
            try
            {
                await ApplyDiffTransactionallyAsync(diff, save).ConfigureAwait(false);
                ConfigReloaded?.Invoke(this, new ConfigReloadedEventArgs(diff.ChangedIds));
                activity.SetTag(TraceContext.FailuresTag, 0);
                activity.SetTag(TraceContext.RolledBackTag, false);
            }
            catch (Exception ex)
            {
                activity.SetTag(TraceContext.FailuresTag, FailureCount(ex));
                activity.SetTag(TraceContext.RolledBackTag, true);
                activity.SetStatus(ActivityStatusCode.Error, ex.Message);
                throw;
            }
        }
        finally
        {
            _applyingConfig = false;
        }
    }

    /// <summary>diff 事务应用（CA-3，P59）：各阶段收集失败——单错抛原因、多错 AggregateException；
    /// 任一失败 → 逆序撤销本次已成功的变更；回滚失败聚合进同一异常上抛
    /// （对齐 Cordis group 事务；diff 增量模式下回滚面更小——旧条目未动无需重建）。
    /// 每步前 ThrowIfShuttingDown（Disposal owns termination：卸载中的组更新不回滚）。</summary>
    private async Task ApplyDiffTransactionallyAsync(ConfigDiff diff, bool save)
    {
        using var activity = StartHostSpan(TraceContext.GroupTransactionActivityName);
        activity.SetTag(TraceContext.GroupTag, "root");

        var applied = new List<Func<Task>>(); // 逆序回滚动作栈（成功一步记一步）
        var failures = new List<Exception>();
        _suppressWriteBack = !save; // CA-15：save=false（watcher 路径）→ 子操作写回抑制（防回环）
        try
        {
            var oldEntries = diff.ConfigChanged.Concat(diff.StructurallyChanged.Select(c => c.Entry))
                .Select(e => FindEntry(_tree, e.Id!))
                .Where(e => e is not null)
                .ToDictionary(e => e!.Id!, e => e!, StringComparer.Ordinal); // 变更前旧条目（回滚素材）

            await ApplyRemovedStageAsync(diff.Removed, failures, applied).ConfigureAwait(false);

            // 结构变更先于新增（P1-7）：叶↔组转换/跨组移动先落位——新增条目才能挂对新父
            await CollectStepAsync(failures, async () =>
            {
                ThrowIfShuttingDown();
                // P0-3（19 号审计 LD-3）：逐条目登记 undo（树替换即记）——中途失败也复原已替换树，
                // 不留半应用态（对齐 Cordis 失败全量重建）
                await ApplyStructuralChangesAsync(diff.StructurallyChanged, oldEntries, applied).ConfigureAwait(false);
            }).ConfigureAwait(false);

            await CollectPerItemAsync(diff.Added, failures, entry => ApplyAddedEntryAsync(entry, applied)).ConfigureAwait(false);

            await CollectPerItemAsync(diff.DisabledFlips, failures, entry => ApplyDisabledFlipAsync(entry, applied)).ConfigureAwait(false);

            await CollectPerItemAsync(diff.ConfigChanged, failures,
                entry => ApplyConfigEntryAsync(entry, oldEntries, applied, save)).ConfigureAwait(false);
        }
        finally
        {
            _suppressWriteBack = false; // 异常/回滚路径同样解除抑制
        }

        if (failures.Count > 0)
        {
            activity.SetTag(TraceContext.OutcomeTag, "rolled-back");
            activity.SetStatus(ActivityStatusCode.Error);
            _suppressWriteBack = true; // 回滚动作同样不写回（树最终回到调用方期望态）
            try
            {
                await RollbackAsync(applied, failures).ConfigureAwait(false);
            }
            finally
            {
                _suppressWriteBack = false;
            }
        }
        else
        {
            activity.SetTag(TraceContext.OutcomeTag, "applied");
        }
    }

    /// <summary>Removed 阶段（D-5，对齐 Cordis group.ts:95-101 回滚面=全量重建含 Removed）：
    /// 删除前捕获原条目+归属；删除后登记复合 undo（组先于子按声明序整体重建并重载）。</summary>
    private async Task ApplyRemovedStageAsync(
        IReadOnlyList<string> removed, List<Exception> failures, List<Func<Task>> applied)
    {
        var removedUndo = removed
            .Select(id => (Id: id, Entry: FindEntry(_tree, id), Loc: LocateEntry(_tree, id)))
            .Where(u => u.Entry is not null)
            .ToList();

        await CollectPerItemAsync(removed, failures, async id =>
        {
            ThrowIfShuttingDown();
            using var activity = StartEntrySpan(id, "cold");
            await RemoveEntryAsync(id).ConfigureAwait(false);
        }).ConfigureAwait(false);

        if (removedUndo.Count == 0)
        {
            return;
        }

        var undo = removedUndo; // 闭包捕获
        applied.Add(async () =>
        {
            foreach (var (rid, rentry, (rparent, rindex)) in undo)
            {
                if (FindEntry(_tree, rid) is not null)
                {
                    continue; // 已随组重建连带恢复
                }

                InsertEntry(_tree, rentry!, rparent, rindex);
                foreach (var leaf in EnumerateActiveLeaves([rentry!]))
                {
                    await LoadEntryAsync(leaf).ConfigureAwait(false); // 失活态不重载（原状态保持）
                }
            }
        });
    }

    /// <summary>新增条目应用（CA-3 + P0-1/P0-2）：
    /// P0-1——按 diff 携带的谱系进父组（修复前：扁平集无 parent → 子叶被插到根）；
    /// P0-2——跳过已随父组 Create 连带加载的子条目（修复前：再 Create 撞 duplicate id → 新组+子必失败）；
    /// 失败清树——CreateEntryAsync 先插树后加载，编译失败须撤树（不留半应用条目）。</summary>
    private async Task ApplyAddedEntryAsync(AddedEntry added, List<Func<Task>> applied)
    {
        ThrowIfShuttingDown();
        if (FindEntry(_tree, added.Entry.Id!) is not null)
        {
            return; // P0-2：Added 扁平集含组+全部子——组已连带加载，去重
        }

        var addedId = added.Entry.Id!;
        using var activity = StartEntrySpan(addedId, "cold");
        try
        {
            await CreateEntryAsync(added.Entry, added.ParentId, added.Position).ConfigureAwait(false);
        }
        catch (Exception)
        {
            await RemoveEntryAsync(addedId).ConfigureAwait(false); // 撤树（未托管插件 = 纯树移除）
            throw;
        }

        applied.Add(() => RemoveEntryAsync(addedId));
    }

    /// <summary>disabled 翻转应用（CA-3）：成功记翻回原值。</summary>
    private async Task ApplyDisabledFlipAsync(EntryOptions entry, List<Func<Task>> applied)
    {
        ThrowIfShuttingDown();
        using var activity = StartEntrySpan(entry.Id!, "cold");
        await SetEntryDisabledAsync(entry.Id!, entry.Disabled == true).ConfigureAwait(false);
        var flipId = entry.Id!;
        var flipBack = entry.Disabled != true;
        applied.Add(() => SetEntryDisabledAsync(flipId, flipBack));
    }

    /// <summary>热更新应用（CA-3，瀑布可否决）：成功记回滚（旧 config）。</summary>
    private async Task ApplyConfigEntryAsync(
        EntryOptions entry,
        IReadOnlyDictionary<string, EntryOptions> oldEntries,
        List<Func<Task>> applied,
        bool save = true)
    {
        ThrowIfShuttingDown();
        using var activity = StartEntrySpan(entry.Id!, "hot");
        PluginUpdating?.Invoke(this, new PluginUpdatingEventArgs(entry.Id!, entry.Config));
        await UpdatePluginAsync(entry.Id!, entry.Config, save).ConfigureAwait(false);
        var oldConfig = oldEntries.GetValueOrDefault(entry.Id!)?.Config;
        var changedId = entry.Id!;
        applied.Add(() => UpdatePluginAsync(changedId, oldConfig));
    }

    /// <summary>逐条目执行 + 失败收集（CA-3：一条失败不阻断同批其余条目——对齐 Cordis allSettled 并行语义）。</summary>
    private static async Task CollectPerItemAsync<T>(
        IReadOnlyList<T> items, List<Exception> failures, Func<T, Task> action)
    {
        foreach (var item in items)
        {
            try
            {
                await action(item).ConfigureAwait(false);
            }
            catch (Exception ex) when (ex is not OperationCanceledException)
            {
                failures.Add(ex);
            }
        }
    }

    /// <summary>单阶段执行 + 失败收集（CA-3：异常经列表上抛聚合，不吞——与 ConfigFileWatcher 同款豁免）。</summary>
    private static async Task CollectStepAsync(
        List<Exception> failures, Func<Task> step)
    {
#pragma warning disable CA1031 // 事务应用链可抛任意异常（编译/校验/加载），收集聚合是本方法职责
        try
        {
            await step().ConfigureAwait(false);
        }
        catch (Exception ex) when (ex is not OperationCanceledException)
        {
            failures.Add(ex);
        }
#pragma warning restore CA1031
    }






    /// <summary>逆序回滚：撤销本次已成功变更；回滚失败聚合进原失败列表一起上抛（CA-3，P59）。</summary>
    private static async Task RollbackAsync(List<Func<Task>> applied, List<Exception> failures)
    {
        for (var i = applied.Count - 1; i >= 0; i--)
        {
#pragma warning disable CA1031 // 回滚链可抛任意异常，聚合上抛是本方法职责（不吞）
            try
            {
                await applied[i]().ConfigureAwait(false);
            }
            catch (Exception ex)
            {
                failures.Add(ex); // 回滚失败聚合（不吞）
            }
#pragma warning restore CA1031
        }

        throw failures.Count == 1
            ? failures[0]
            : new AggregateException(failures);
    }

    /// <summary>结构变应用（两阶段，P57-T5）：先整体替换树——组级 isolate 声明先落位，
    /// 叶子重载时 BuildIsolateMap 读到的已是新谱系；再逐叶子冷重启（组条目本身无运行时）。</summary>
    /// <summary>结构变更应用（CA-3 + P0-3 + P1-7）：逐条目"落位（移除旧位 + 按新谱系插入）→
    /// 即刻登记 undo → 叶子重载"。P1-7：形状（叶↔组）与归属（跨组移动）入结构键——
    /// 落位用新树 (parent, position)，undo 复原旧位置（对齐 entry.ts:194 group 变 = replace + tree.ts 移动记账）。</summary>
    private async Task ApplyStructuralChangesAsync(
        IReadOnlyList<StructuralChange> changed,
        IReadOnlyDictionary<string, Keystone.Config.Entries.EntryOptions> oldEntries,
        List<Func<Task>> applied)
    {
        foreach (var change in changed)
        {
            ThrowIfShuttingDown();
            using var activity = StartEntrySpan(change.Entry.Id!, "cold");
            var entry = change.Entry;
            var oldEntry = oldEntries.GetValueOrDefault(entry.Id!);
            var (oldParent, oldIndex) = LocateEntry(_tree, entry.Id!);
            RemoveFromTree(_tree, entry.Id!);
            InsertEntry(_tree, entry, change.ParentId, change.Position);
            if (oldEntry is { } prev)
            {
                var undoId = entry.Id!;
                applied.Add(async () =>
                {
                    RemoveFromTree(_tree, undoId);
                    InsertEntry(_tree, prev, oldParent, oldIndex);
                    if (!prev.IsGroup)
                    {
                        await ReloadPluginAsync(undoId).ConfigureAwait(false);
                    }
                });
            }

            if (!entry.IsGroup)
            {
                PluginReloading?.Invoke(this, new PluginReloadingEventArgs(entry.Id!));
                await ReloadPluginAsync(entry.Id!).ConfigureAwait(false);
            }
            else
            {
                // P1-7：叶→组转换（或组结构变）——新挂子叶随组加载（Added 阶段的去重会跳过
                // 已在树的子条目，加载责任在此）；已托管子叶不重复重启
                foreach (var leaf in EnumerateActiveLeaves([entry]))
                {
                    if (!IsHosted(leaf.Id!))
                    {
                        await LoadEntryAsync(leaf).ConfigureAwait(false);
                    }
                }
            }
        }
    }

    /// <summary>条目当前是否已托管（运行中插件存在）。</summary>
    private bool IsHosted(string id)
        => _plugins.Any(p => string.Equals(p.EntryId, id, StringComparison.Ordinal));

    /// <summary>
    /// 启用配置文件监听（DC-9，08 §6 触发源）：文件变更（防抖合并）→ 重读文件 →
    /// <see cref="ApplyConfigAsync"/>。失败保留旧树（08 §6"最后好树保持运行"）。
    /// </summary>
    public void EnableConfigWatch()
    {
        ThrowIfShuttingDown();
        var path = _options.ConfigFilePath
            ?? throw new KeystoneException(ErrorCode.ConfigValidationFailed,
                "ConfigFilePath is not configured — nothing to watch");
        if (_configWatcher is not null)
        {
            return; // 幂等
        }

        _configWatcher = new ConfigFileWatcher(path, async () =>
        {
            // P0-4/P2-1（19 号审计 LD-11/IN-2 + LD-10/IN-1）：与 StartAsync 同管线——
            // 重读时重跑静态插值 + ConfigPatches（Cordis 每次 _apply 都 applyPatches；
            // 修复前裸 Parse → !!env 字面注入、patch 覆盖被文件回退）
            var yaml = await File.ReadAllTextAsync(path).ConfigureAwait(false);
            var tree = Keystone.Config.Entries.EntryParser.Parse(yaml, BuildInterpolator());
            var patched = ApplyConfigPatches(tree);
            // CA-15：文件已是新值——不写回（防回环写）
            await ApplyConfigAsync(patched, save: false).ConfigureAwait(false);
        }, _options.Watchers.ConfigFileDebounce);
    }

    /// <summary>
    /// 启用插件源文件监听（CA-2，P62，08 §6 第一触发源；与 EnableConfigWatch 对称，opt-in）：
    /// 源文件变更（防抖合并）→ 按 manifest.Main 文件名匹配 active 条目 → 冷重启
    /// <see cref="ReloadPluginAsync"/>（重编译 + 换 ALC + quiesce 旧实例）。
    /// 编译失败 → 插件 FAILED（隔离语义，不崩宿主）。仅 LocalPluginSource roots 形态可监听。
    /// </summary>
    public void EnablePluginWatch()
    {
        ThrowIfShuttingDown();
        if (_pluginWatcher is not null)
        {
            return; // 幂等
        }

        var roots = (_options.PluginSource as Keystone.Runtime.Plugins.Loading.LocalPluginSource)?.Roots
            ?? throw new KeystoneException(ErrorCode.ConfigValidationFailed,
                "PluginSource is not a LocalPluginSource — no plugin roots to watch");
        if (roots.Length == 0)
        {
            throw new KeystoneException(ErrorCode.ConfigValidationFailed, "no plugin roots configured to watch");
        }

        _pluginWatcher = new PluginFileWatcher(
            roots[0], file => OnPluginSourceChangedAsync(file, roots), _options.Watchers.PluginFileDebounce);
    }

    private async Task OnPluginSourceChangedAsync(string file, string[] roots)
    {
        var fileName = Path.GetFileName(file);
        // 按 manifest.Main 文件名匹配 active 条目（roots 下约定布局）
        var matches = EnumerateActiveLeaves([.. _tree])
            .Where(entry => string.Equals(
                Path.GetFileName(_options.ManifestProvider(entry).Main),
                fileName,
                StringComparison.Ordinal))
            .Select(entry => entry.Id!)
            .ToList();
        foreach (var id in matches)
        {
            ThrowIfShuttingDown();
            PluginReloading?.Invoke(this, new PluginReloadingEventArgs(id)); // 双轨事件（F9）
            await ReloadPluginAsync(id).ConfigureAwait(false); // 冷重启管线（编译失败 → FAILED 隔离）
        }
    }

    // ── 管理面事件：PatchContext（waterfall 可否决，F9）──

    /// <summary>订阅上下文补丁瀑布（不调 next 即否决）。</summary>
    public IDisposable SubscribePatchContext(Func<PatchContextEventArgs, Func<Task>, Task> handler)
    {
        ArgumentNullException.ThrowIfNull(handler);
        _patchContextHandlers.Add(handler);
        return new Subscription(() => _patchContextHandlers.Remove(handler));
    }

    /// <summary>执行上下文补丁（瀑布链，可否决）。</summary>
    public async Task PatchContextAsync(EntryOptions entry, Func<Task> apply)
    {
        ArgumentNullException.ThrowIfNull(entry);
        ArgumentNullException.ThrowIfNull(apply);

        Func<Task> next = apply;
        for (var i = _patchContextHandlers.Count - 1; i >= 0; i--)
        {
            var handler = _patchContextHandlers[i];
            var inner = next;
            next = () => handler(new PatchContextEventArgs(entry), inner);
        }

        await next().ConfigureAwait(false);
    }

    /// <summary>
    /// P70-T3 接线（ADR-0018）：监督决策 → 根总线事实（fire-and-forget——监督路径不被观测侧
    /// 拖慢/打断）；慢阈值经域默认下传（Spawn 未显式给时生效）。
    /// </summary>
    private CapabilityDomain CreateObservabilityWiredDomain()
        => CapabilityDomain.Create(
            _options.CapabilityDomainName,
            onSupervision: decision => _rootContext?.EmitFireAndForget(
                new Keystone.Runtime.Events.ActorRestartedFact(
                    decision.InstanceName, decision.Reason.Message)),
            slowRequestThreshold: _options.Observability.SlowRequestThreshold,
            resultCacheCapacity: _options.ResultCacheCapacity);

    /// <summary>
    /// P70-T2（ADR-0018 L3）：OTel 接线——AddSource 订阅 Runtime 探针源；Console 默认开
    /// （用户裁定）；OTLP 可选；采样率 &lt;1.0 启用比例采样（只控导出——功能保底 listener
    /// 在探针层恒应答，GetCurrentTaskId 等进程内功能不受采样影响）。
    /// </summary>
    private void ConfigureObservability()
    {
        var obs = _options.Observability;
        if (!obs.Enabled)
        {
            return; // 不建 provider：无导出（探针照常——功能保底独立于导出）
        }

        var builder = Sdk.CreateTracerProviderBuilder()
            .AddSource(Keystone.Runtime.Trace.TraceContext.SourceName)
            .SetResourceBuilder(ResourceBuilder.CreateDefault().AddService("keystone"));

        if (obs.SampleRatio is < 1.0 and >= 0)
        {
            builder = builder.SetSampler(new TraceIdRatioBasedSampler(obs.SampleRatio));
        }

        if (obs.ConsoleEnabled)
        {
            builder = builder.AddConsoleExporter();
        }

        if (obs.OtlpEndpoint is { } endpoint)
        {
            builder = builder.AddOtlpExporter(o => o.Endpoint = new Uri(endpoint));
        }

        _tracerProvider = builder.Build();

        // P70-T5（ADR-0018 L3）：指标导出管线——7 指标经 Console/OTLP 可见（与 span 同源同开关；
        // 采样只控 trace，不控 metric）
        var meterBuilder = Sdk.CreateMeterProviderBuilder()
            .AddMeter(Keystone.Runtime.Trace.KeystoneMeter.Name)
            .SetResourceBuilder(ResourceBuilder.CreateDefault().AddService("keystone"));

        if (obs.ConsoleEnabled)
        {
            meterBuilder = meterBuilder.AddConsoleExporter();
        }

        if (obs.OtlpEndpoint is { } meterEndpoint)
        {
            meterBuilder = meterBuilder.AddOtlpExporter(o => o.Endpoint = new Uri(meterEndpoint));
        }

        _meterProvider = meterBuilder.Build();
    }

    /// <summary>开启宿主配置切片 span（P70-T4，ADR-0018 L1）：功能保底 listener 恒应答 →
    /// 非空保证（与 <see cref="TraceContext.StartTask"/> 同契约）。</summary>
    private static Activity StartHostSpan(string name)
        => TraceContext.SourceForHosting.StartActivity(name)
           ?? throw new InvalidOperationException(
               "TraceContext functional guarantee listener missing; host span requires non-null activity");

    /// <summary>逐条目应用 span（ADR-0018 L1：keystone.config.entry——entry.id / channel）。</summary>
    private static Activity StartEntrySpan(string entryId, string channel)
    {
        var activity = StartHostSpan(TraceContext.ConfigEntryActivityName);
        activity.SetTag(TraceContext.EntryIdTag, entryId);
        activity.SetTag(TraceContext.ChannelTag, channel);
        return activity;
    }

    /// <summary>config 键集串接（hotupdate span 的 old→new keys 标签，稳定排序）。</summary>
    private static string JoinKeys(IReadOnlyDictionary<string, object?> config)
        => string.Join(",", config.Keys.OrderBy(k => k, StringComparer.Ordinal));

    /// <summary>事务失败数（单错=1；AggregateException=内层数——RollbackAsync 聚合上抛）。</summary>
    private static int FailureCount(Exception ex)
        => ex is AggregateException agg ? agg.InnerExceptions.Count : 1;

    public async ValueTask DisposeAsync()
    {
        await ShutdownAsync().ConfigureAwait(false);
        _tracerProvider?.Dispose(); // P70-T2：最后拆——关闭路径 span 仍在导出面
        _meterProvider?.Dispose(); // P70-T5：指标导出随宿主收口（周期导出线程 + reader 一并释放）
        _configWriter?.Dispose(); // DC-15：写回器随宿主释放
        _retention?.Dispose(); // DC-18：定时 Prune 随宿主停止
        _configWatcher?.Dispose(); // DC-9：配置监听随宿主停止
    }

    // ── 内部 ──

    /// <summary>条目生效 isolate map（P57-T5）：沿谱系外→内累积（组声明 #groupId / 叶自声明 #leafId / @label）。
    /// 同一 map 同时注入 context 工厂与 PluginRuntime（门控域 == 解析域，18 §2 第 3 步）。</summary>
    private IReadOnlyDictionary<string, string>? BuildIsolateMap(string entryId)
        => IsolateMapResolver.Resolve(FindEntryPath(_tree, entryId) ?? []);

    /// <summary>根→目标的谱系链（含目标自身；用于 isolate 生效域解析）。</summary>
    private static List<EntryOptions>? FindEntryPath(IReadOnlyList<EntryOptions> entries, string id, List<EntryOptions>? path = null)
    {
        path ??= [];
        foreach (var entry in entries)
        {
            path.Add(entry);
            if (string.Equals(entry.Id, id, StringComparison.Ordinal))
            {
                return path;
            }

            if (entry.Group is { } children && FindEntryPath(children, id, path) is { } found)
            {
                return found;
            }

            path.RemoveAt(path.Count - 1);
        }

        return null;
    }

    private async Task LoadEntryAsync(EntryOptions entry)
    {
        var manifest = _options.ManifestProvider(entry);
        var source = _options.PluginSource is { } pluginSource
            ? await pluginSource.FetchAsync(manifest).ConfigureAwait(false) // DC-19：获取端抽象优先
            : _options.SourceProvider(entry);

        // G-C1 配置注入（16-cordis-gap-review）：schema 校验 + 默认值补齐后传入插件。
        // 校验失败 → 该插件 FAILED（09 §2 隔离语义：插件失败不整域回滚），不阻断其他插件。
        IReadOnlyDictionary<string, object?>? config;
        try
        {
            config = await ResolvePluginConfigAsync(entry).ConfigureAwait(false);
        }
        catch (Keystone.Core.Errors.KeystoneException ex) when (string.Equals(ex.Code, Keystone.Core.Errors.ErrorCode.ConfigValidationFailed, StringComparison.Ordinal))
        {
            _failedEntries.Add(entry.Id!);
            EntryInit?.Invoke(this, new EntryInitEventArgs(entry));
            return;
        }

        _failedEntries.Remove(entry.Id!); // P72-T1：重试加载成功 → 恢复出口（GetPluginState 不再恒 Failed）

        var isolateMap = BuildIsolateMap(entry.Id!);
        var loader = await PluginLoader.CreateAsync(
            source, manifest, _discovery, id => new ContextFacade(id, _rootContext, isolateMap: isolateMap), config, isolateMap,
            quiesceTimeout: FrameworkSettingsEffective.QuiesceTimeout,
            dependencyTimeout: FrameworkSettingsEffective.DependencyWaitTimeout).ConfigureAwait(false);
        _plugins.Add(new HostedPlugin(entry.Id!, loader));
        EntryInit?.Invoke(this, new EntryInitEventArgs(entry)); // 统一加载入口（F9）
    }

    /// <summary>G-C1：条目 config → 插件 config（无 schema 声明则原始直传；有则校验+默认值）。</summary>
    /// <summary>P73：解析后的 raw 视图（无订阅对象——判定/落盘/比较用真源）。</summary>
    private async Task<IReadOnlyDictionary<string, object?>?> ResolvePluginConfigRawAsync(EntryOptions entry)
    {
        if (entry.Config is null)
        {
            return null;
        }

        var schema = _options.ConfigSchemaProvider(entry);
        if (schema is null)
        {
            return entry.Config as IReadOnlyDictionary<string, object?>
                ?? new Dictionary<string, object?>(StringComparer.Ordinal) { ["value"] = entry.Config };
        }

        var resolver = new ConfigResolver();
        var resolved = await resolver
            .ResolveAsync(entry.Config, schema, _options.ConfigFilters, CancellationToken.None)
            .ConfigureAwait(false);
        return resolved as IReadOnlyDictionary<string, object?>
            ?? new Dictionary<string, object?>(StringComparer.Ordinal) { ["value"] = resolved };
    }

    /// <summary>P73：插件消费面——raw 解析 + volatile 槽位订阅注入（loader 创建/更新走此入口）。</summary>
    private async Task<IReadOnlyDictionary<string, object?>?> ResolvePluginConfigAsync(EntryOptions entry)
    {
        var raw = await ResolvePluginConfigRawAsync(entry).ConfigureAwait(false);
        if (raw is null)
        {
            return null;
        }

        var schema = _options.ConfigSchemaProvider(entry);
        return schema is null ? raw : WrapVolatileFields(raw, schema);
    }

    /// <summary>
    /// P73（ADR-0019）：schema 声明 volatile 的字段槽位注入 <see cref="IConfigSubscription"/>
    /// （替代普通值——插件订阅变更或读 Current；对齐 Cordis "volatile 字段是引用"模型，
    /// C# 化为显式订阅）。同槽位已存在订阅时保持实例身份（原地通道重入不换对象）。
    /// </summary>
    private IReadOnlyDictionary<string, object?> WrapVolatileFields(
        IReadOnlyDictionary<string, object?> map, ConfigSchema schema)
    {
        var volatileNames = schema.VolatileFieldNames;
        if (volatileNames.Count == 0)
        {
            return map; // 无 volatile 声明——零开销直通（既有插件不受影响）
        }

        var wrapped = new Dictionary<string, object?>(map, StringComparer.Ordinal);
        foreach (var name in volatileNames)
        {
            if (!wrapped.TryGetValue(name, out var raw) || raw is IConfigSubscription)
            {
                continue; // 缺省槽位无值不包 / 已是订阅（重入保持身份）
            }

            wrapped[name] = ConfigSubscriptionFactory.For(raw);
        }

        return wrapped;
    }

    /// <summary>P73：wrap 的逆操作——subscription 槽位解出 Current（比较/落盘用 raw 视图）。</summary>
    private static IReadOnlyDictionary<string, object?>? UnwrapVolatileFields(
        IReadOnlyDictionary<string, object?>? map)
    {
        if (map is null)
        {
            return null;
        }

        var hasSubscription = map.Values.Any(v => v is IConfigSubscription);
        if (!hasSubscription)
        {
            return map; // 快路径：无订阅槽位原样返回
        }

        var raw = new Dictionary<string, object?>(map, StringComparer.Ordinal);
        foreach (var (key, value) in map)
        {
            if (value is IConfigSubscription subscription)
            {
                raw[key] = subscription switch
                {
                    IConfigSubscription<string> s => (object?)s.Current,
                    IConfigSubscription<bool> b => b.Current,
                    IConfigSubscription<int> i => i.Current,
                    IConfigSubscription<long> l => l.Current,
                    IConfigSubscription<double> d => d.Current,
                    _ => raw[key], // 白名单外不包装——不会到达
                };
            }
        }

        return raw;
    }

    /// <summary>DC-8：按选项构建静态插值器（任一提供者配置才启用；否则 null = 不插值）。</summary>
    private Keystone.Config.Interpolation.StaticInterpolator? BuildInterpolator()
        => _options.EnvProvider is not null || _options.FileProvider is not null
            ? new Keystone.Config.Interpolation.StaticInterpolator(
                _options.EnvProvider ?? (_ => null),
                _options.FileProvider ?? (_ => null))
            : null;

    /// <summary>挂起/恢复条目（DC-16，08 §3）：disabled=true 卸载但树保留（挂起不删）；false 加载恢复。</summary>
    public async Task SetEntryDisabledAsync(string id, bool disabled)
    {
        ThrowIfShuttingDown();
        ArgumentException.ThrowIfNullOrWhiteSpace(id);

        var entry = FindEntry(_tree, id)
            ?? throw new KeystoneException(ErrorCode.ConfigValidationFailed, $"entry not found: {id}");
        var updated = entry with { Disabled = disabled ? true : null };

        if (updated.IsGroup)
        {
            // P1-6（19 号审计 LD-13，对齐 entry.ts:88-98 + group.ts:108-112）：组翻转级联子叶——
            // 修复前只动组条目：disable 子叶照跑；enable 子叶不恢复
            if (disabled)
            {
                foreach (var leaf in EnumerateLeaves(updated.Group!))
                {
                    await DisposeHostedAsync(leaf.Id!).ConfigureAwait(false); // 级联卸载（树保留）
                }
            }
            else if (!IsAnyAncestorDisabled(id))
            {
                foreach (var leaf in EnumerateActiveLeaves([updated]))
                {
                    await LoadEntryAsync(leaf).ConfigureAwait(false); // 级联恢复（失活子叶不复活）
                }
            }
        }
        else
        {
            var hosted = _plugins.FirstOrDefault(p => string.Equals(p.EntryId, id, StringComparison.Ordinal));
            if (disabled)
            {
                if (hosted is not null)
                {
                    EntryDisposing?.Invoke(this, new EntryDisposingEventArgs(id, active: true));
                    await hosted.Loader.DisposeAsync().ConfigureAwait(false); // 卸载（条目保留）
                    _plugins.Remove(hosted);
                }
            }
            else if (hosted is null && !IsAnyAncestorDisabled(id))
            {
                // P1-6 旁路修复：祖先挂起时不得直载（修复前 disabled 组内叶单独 re-enable 绕过检查）
                await LoadEntryAsync(updated).ConfigureAwait(false); // 改回即恢复（08 §3）
            }
        }

        ReplaceEntry(_tree, updated);
        ScheduleWriteBack();
    }

    /// <summary>P1-6：谱系祖先挂起检查（任何祖先组 disabled → true）。</summary>
    private bool IsAnyAncestorDisabled(string id)
        => AncestorDisabled(_tree, id) ?? false;

    /// <summary>递归找 id 的祖先链；返回是否有挂起祖先；null = 条目不在树（调用方已保证存在）。</summary>
    private static bool? AncestorDisabled(IReadOnlyList<EntryOptions> entries, string id)
    {
        foreach (var entry in entries)
        {
            if (string.Equals(entry.Id, id, StringComparison.Ordinal))
            {
                return false; // 命中——本层无挂起祖先
            }

            if (entry.Group is { } children && AncestorDisabled(children, id) is { } found)
            {
                return found || entry.Disabled == true; // 深层结果 + 本组状态
            }
        }

        return null;
    }

    private static IEnumerable<EntryOptions> EnumerateLeaves(IEnumerable<EntryOptions> entries)
    {
        foreach (var entry in entries)
        {
            if (entry.Group is not null)
            {
                foreach (var child in EnumerateLeaves(entry.Group))
                {
                    yield return child;
                }
            }
            else
            {
                yield return entry;
            }
        }
    }

    /// <summary>
    /// DC-16（08 §3）：挂起条目枚举——disabled=true（自身或祖先）的叶子排除；
    /// 组条目自身永不被挂起（其子树跟随组 disabled 继承）。
    /// </summary>
    private static IEnumerable<EntryOptions> EnumerateActiveLeaves(IEnumerable<EntryOptions> entries)
    {
        foreach (var entry in entries)
        {
            if (entry.Disabled == true)
            {
                continue; // 父组挂起 → 整个子树不参与加载
            }

            if (entry.Group is not null)
            {
                foreach (var child in EnumerateActiveLeaves(entry.Group))
                {
                    yield return child;
                }
            }
            else
            {
                yield return entry;
            }
        }
    }

    private static EntryOptions? FindEntry(IEnumerable<EntryOptions> entries, string id)
    {
        foreach (var entry in entries)
        {
            if (string.Equals(entry.Id, id, StringComparison.Ordinal))
            {
                return entry;
            }

            if (entry.Group is not null && FindEntry(entry.Group, id) is { } child)
            {
                return child;
            }
        }

        return null;
    }

    private static void RemoveFromTree(List<EntryOptions> entries, string id)
    {
        for (var i = entries.Count - 1; i >= 0; i--)
        {
            var entry = entries[i];
            if (string.Equals(entry.Id, id, StringComparison.Ordinal))
            {
                entries.RemoveAt(i);
                return;
            }

            if (entry.Group is not null)
            {
                var group = entry.Group.ToList();
                var before = group.Count;
                RemoveFromTree(group, id);
                if (group.Count != before)
                {
                    entries[i] = entry with { Group = group }; // 组条目不可变列表 → 重建
                    return;
                }
            }
        }
    }

    private static void InsertEntry(List<EntryOptions> entries, EntryOptions entry, string? parent, int? position)
    {
        if (parent is null)
        {
            if (position is { } index && index >= 0 && index < entries.Count)
            {
                entries.Insert(index, entry); // 指定插入位置（09 §5 position 参数）
                return;
            }

            entries.Add(entry);
            return;
        }

        var parentEntry = FindEntry(entries, parent)
            ?? throw new KeystoneException(ErrorCode.ConfigValidationFailed, $"parent group not found: {parent}");
        if (parentEntry.Group is null)
        {
            throw new KeystoneException(ErrorCode.ConfigValidationFailed, $"entry '{parent}' is not a group");
        }

        // EntryOptions.Group 是不可变列表——重建组条目
        List<EntryOptions> children;
        if (position is { } childIndex && childIndex >= 0 && childIndex < parentEntry.Group.Count)
        {
            children = [.. parentEntry.Group];
            children.Insert(childIndex, entry);
        }
        else
        {
            children = [.. parentEntry.Group, entry];
        }

        var updatedParent = parentEntry with { Group = children };
        ReplaceEntry(entries, updatedParent);
    }

    private static void ReplaceEntry(List<EntryOptions> entries, EntryOptions updated)
    {
        for (var i = 0; i < entries.Count; i++)
        {
            if (string.Equals(entries[i].Id, updated.Id, StringComparison.Ordinal))
            {
                entries[i] = updated;
                return;
            }
        }
    }

    private sealed class HostedPlugin
    {
        public HostedPlugin(string entryId, PluginLoader loader)
        {
            EntryId = entryId;
            Loader = loader;
        }

        public string EntryId { get; }

        public PluginLoader Loader { get; }
    }

    private sealed class Subscription : IDisposable
    {
        private readonly Action _unsubscribe;
        private bool _disposed;

        public Subscription(Action unsubscribe)
        {
            _unsubscribe = unsubscribe;
        }

        public void Dispose()
        {
            if (_disposed)
            {
                return;
            }

            _disposed = true;
            _unsubscribe();
            GC.SuppressFinalize(this);
        }
    }
}

namespace Keystone.Core.Errors;

/// <summary>
/// 框架级错误码表（M6 定稿，doc 12 §8）：格式 <c>KS:{CATEGORY}:{NAME}</c>。
/// 与 <see cref="Contracts.TaskResult.ErrorCode"/>（doc 06 §1）和
/// <see cref="KeystoneException.Code"/> 共用；业务代码不得依赖消息文本做控制流。
/// </summary>
/// <remarks>
/// <para><b>码表语义</b>：错误码是跨域稳定契约——类别前缀（CORE / LIFECYCLE / GATING / CONFIG /
/// PIPELINE / RELIABILITY）划分失败域，<c>NAME</c> 为域内稳定枚举名；码值一经发布不改义，
/// 新增码须同步登记进 <see cref="All"/> 并通过 <see cref="IsKnown"/> 校验。</para>
/// <para><b>消费约定</b>：调用方按码值（Ordinal 相等）分流控制流；<see cref="KeystoneException"/> 上的
/// 消息文本仅供排障阅读，禁止作为判断依据（fail-fast：未知码即编码错误）。</para>
/// </remarks>
/// <example>
/// <code>
/// // 生产侧：从码表取码，经 KeystoneException.Code 或 TaskResult.ErrorCode 跨域携带
/// throw new KeystoneException(ErrorCode.ConfigValidationFailed, "端口越界");
///
/// // 消费侧：按码分流（不解析消息文本）；未知码 = 编码错误 fail-fast
/// if (!ErrorCode.IsKnown(result.ErrorCode ?? string.Empty))
/// {
///     throw new InvalidOperationException($"未知错误码: {result.ErrorCode}");
/// }
/// </code>
/// </example>
public static class ErrorCode
{
    // ── CORE：通用 ──
    /// <summary>通用兜底错误码。</summary>
    public const string Generic = "KS:CORE:GENERIC";
    /// <summary>入参非法。</summary>
    public const string InvalidArgument = "KS:CORE:INVALID_ARGUMENT";
    /// <summary>当前状态不允许该操作。</summary>
    public const string InvalidOperation = "KS:CORE:INVALID_OPERATION";
    /// <summary>不支持的能力或操作。</summary>
    public const string Unsupported = "KS:CORE:UNSUPPORTED";
    /// <summary>框架内部错误。</summary>
    public const string Internal = "KS:CORE:INTERNAL";
    /// <summary>服务重复注册。</summary>
    public const string ServiceAlreadyRegistered = "KS:CORE:SERVICE_ALREADY_REGISTERED";

    // ── LIFECYCLE：插件生命周期（ADR-0005）──
    /// <summary>插件生命周期状态迁移非法。</summary>
    public const string LifecycleInvalidState = "KS:LIFECYCLE:INVALID_STATE";
    /// <summary>插件加载失败。</summary>
    public const string LifecycleLoadFailed = "KS:LIFECYCLE:LOAD_FAILED";
    /// <summary>插件卸载失败。</summary>
    public const string LifecycleUnloadFailed = "KS:LIFECYCLE:UNLOAD_FAILED";
    /// <summary>静默（quiesce）等待超时。</summary>
    public const string LifecycleQuiesceTimeout = "KS:LIFECYCLE:QUIESCE_TIMEOUT";

    // ── GATING：依赖门控（ADR-0007）──
    /// <summary>依赖门控等待超时。</summary>
    public const string GatingDependencyTimeout = "KS:GATING:DEPENDENCY_TIMEOUT";
    /// <summary>检测到循环依赖。</summary>
    public const string GatingCircularDependency = "KS:GATING:CIRCULAR_DEPENDENCY";
    /// <summary>依赖的服务未注册。</summary>
    public const string GatingServiceNotFound = "KS:GATING:SERVICE_NOT_FOUND";

    // ── CONFIG：配置层（ADR-0013/0014）──
    /// <summary>配置校验失败。</summary>
    public const string ConfigValidationFailed = "KS:CONFIG:VALIDATION_FAILED";
    /// <summary>配置提供器读取失败。</summary>
    public const string ConfigProviderFailed = "KS:CONFIG:PROVIDER_FAILED";
    /// <summary>配置文件缺失。</summary>
    public const string ConfigFileNotFound = "KS:CONFIG:FILE_NOT_FOUND";

    // ── PIPELINE：管道执行（ADR-0006）──
    /// <summary>管道执行失败。</summary>
    public const string PipelineExecutionFailed = "KS:PIPELINE:EXECUTION_FAILED";
    /// <summary>熔断器打开，可靠性中间件拒绝执行。</summary>
    public const string ReliabilityCircuitOpen = "KS:RELIABILITY:CIRCUIT_OPEN";
    /// <summary>中间件拒绝继续执行。</summary>
    public const string PipelineMiddlewareRejected = "KS:PIPELINE:MIDDLEWARE_REJECTED";
    /// <summary>任务在管道执行中被取消。</summary>
    public const string PipelineCancelled = "KS:PIPELINE:CANCELLED";

    /// <summary>码表全量（供校验/诊断/回写 doc 12 §8 M6）。</summary>
    public static IReadOnlyList<string> All { get; } =
    [
        Generic,
        InvalidArgument,
        InvalidOperation,
        Unsupported,
        Internal,
        ServiceAlreadyRegistered,
        LifecycleInvalidState,
        LifecycleLoadFailed,
        LifecycleUnloadFailed,
        LifecycleQuiesceTimeout,
        GatingDependencyTimeout,
        GatingCircularDependency,
        GatingServiceNotFound,
        ConfigValidationFailed,
        ConfigProviderFailed,
        ConfigFileNotFound,
        PipelineExecutionFailed,
        PipelineMiddlewareRejected,
        PipelineCancelled,
        ReliabilityCircuitOpen,
    ];

    /// <summary>码是否在表中（未知码 = 编码错误，fail-fast）。</summary>
    /// <param name="code">待校验的错误码。</param>
    /// <returns>错误码在码表中返回 true，否则 false。</returns>
    public static bool IsKnown(string code) => All.Contains(code, StringComparer.Ordinal);
}

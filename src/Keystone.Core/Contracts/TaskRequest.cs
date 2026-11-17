namespace Keystone.Core.Contracts;

/// <summary>
/// 进入管道的任务（接口层形状，doc 06 §1）：运行态对象，含取消传播贯穿全链。
/// 跨域序列化使用 <see cref="TaskEnvelope"/>（载荷以字节承载，具体类型由能力域契约序列化，
/// 规则 0 第 3 条：源生成友好契约）。
/// </summary>
/// <remarks>
/// <para><b>运行态语义</b>：TaskRequest 只在进程/管道内流转——<see cref="Payload"/> 保持对象形态，
/// <see cref="CancellationToken"/> 沿管道贯穿传播并可在任意中间件取消；两者都不参与序列化。</para>
/// <para><b>跨域边界</b>：越过能力域边界时须经 <see cref="TaskEnvelope.FromRequest"/> 显式转换为
/// <see cref="TaskEnvelope"/>（载荷先按能力域契约序列化为字节，取消令牌被剔除），
/// 不得直接序列化本记录。</para>
/// </remarks>
/// <example>
/// <code>
/// // 管道内（运行态）：对象载荷 + 取消令牌直接可用
/// var request = new TaskRequest(TaskId.New(), ParentTaskId: null, "docs", "read", payload, cancellationToken);
///
/// // 跨域前：载荷按能力域契约序列化为字节，再构建信封（取消令牌不随信封传播）
/// byte[] payloadBytes = SerializeByCapabilityContract(request.Payload);
/// var envelope = TaskEnvelope.FromRequest(request, payloadBytes);
/// </code>
/// </example>
/// <param name="TaskId">任务标识（全局唯一幂等键）。</param>
/// <param name="ParentTaskId">父任务标识（根任务为 null）。</param>
/// <param name="Capability">能力域标识。</param>
/// <param name="Operation">能力域内操作名。</param>
/// <param name="Payload">载荷对象（运行态；跨域前经契约序列化为字节）。</param>
/// <param name="CancellationToken">取消令牌（运行态传播，不参与序列化）。</param>
public sealed record TaskRequest(
    TaskId TaskId,
    TaskId? ParentTaskId,
    string Capability,
    string Operation,
    object? Payload,
    CancellationToken CancellationToken);

namespace Keystone.Core.Contracts;

/// <summary>
/// 进入管道的任务（接口层形状，doc 06 §1）：运行态对象，含取消传播贯穿全链。
/// 跨域序列化使用 <see cref="TaskEnvelope"/>（载荷以字节承载，具体类型由能力域契约序列化，
/// 规则 0 第 3 条：源生成友好契约）。
/// </summary>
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

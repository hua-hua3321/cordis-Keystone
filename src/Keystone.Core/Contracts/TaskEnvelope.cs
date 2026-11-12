using MessagePack;

namespace Keystone.Core.Contracts;

/// <summary>
/// 跨域序列化信封（DTO，[MessagePackObject] 源生成，规则 0 第 3 条）：
/// 任务元数据 + 载荷字节（<see cref="PayloadBytes"/>）。载荷的具体类型由能力域契约序列化
/// （doc 06 §6：跨域边界显式序列化契约，MessagePack 默认）。
/// </summary>
[MessagePackObject]
public sealed record TaskEnvelope
{
    /// <summary>任务标识（接口层 TaskId 的 Guid 形态）。</summary>
    [Key(0)]
    public Guid TaskId { get; init; }

    /// <summary>父任务标识（根任务为 null）。</summary>
    [Key(1)]
    public Guid? ParentTaskId { get; init; }

    /// <summary>能力域标识。</summary>
    [Key(2)]
    public string? Capability { get; init; }

    /// <summary>能力域内操作名。</summary>
    [Key(3)]
    public string? Operation { get; init; }

    /// <summary>载荷字节（具体类型由能力域契约序列化）。</summary>
    [Key(4)]
    public byte[]? PayloadBytes { get; init; }

    /// <summary>从接口层任务构建信封（取消令牌不序列化——运行态传播）。</summary>
    /// <param name="request">接口层任务（取消令牌不参与序列化）。</param>
    /// <param name="payloadBytes">已按能力域契约序列化的载荷字节（不可为 null）。</param>
    /// <returns>跨域传输信封。</returns>
    public static TaskEnvelope FromRequest(TaskRequest request, byte[] payloadBytes)
    {
        ArgumentNullException.ThrowIfNull(request);
        ArgumentNullException.ThrowIfNull(payloadBytes);

        return new TaskEnvelope
        {
            TaskId = request.TaskId.Value,
            ParentTaskId = request.ParentTaskId?.Value,
            Capability = request.Capability,
            Operation = request.Operation,
            PayloadBytes = payloadBytes,
        };
    }
}

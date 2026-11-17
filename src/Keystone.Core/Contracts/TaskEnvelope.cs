using MessagePack;

namespace Keystone.Core.Contracts;

/// <summary>
/// 跨域序列化信封（DTO，[MessagePackObject] 源生成，规则 0 第 3 条）：
/// 任务元数据 + 载荷字节（<see cref="PayloadBytes"/>）。载荷的具体类型由能力域契约序列化
/// （doc 06 §6：跨域边界显式序列化契约，MessagePack 默认）。
/// </summary>
/// <remarks>
/// <para><b>跨域序列化契约</b>：信封是能力域之间唯一允许的传输形状——任务元数据
/// （<see cref="TaskId"/>/<see cref="ParentTaskId"/>/<see cref="Capability"/>/<see cref="Operation"/>）
/// 以标量直接承载，载荷必须先按能力域契约显式序列化为 <see cref="PayloadBytes"/> 字节再填入；
/// 信封整体经 MessagePack（源生成契约）跨域传输，接收方按 Capability + Operation 对应的契约
/// 反序列化载荷。双端均不得依赖进程内 CLR 类型或消息文本做控制流（跨域边界显式契约，规则 0 第 3 条）。</para>
/// <para><b>非序列化项</b>：CancellationToken 属运行态，不进入信封、不随跨域传播，
/// 由 <see cref="FromRequest"/> 构建时显式剔除。</para>
/// </remarks>
/// <example>
/// <code>
/// // 发送方：接口层任务 + 按能力域契约序列化的载荷字节 → 跨域信封
/// byte[] payloadBytes = SerializeByCapabilityContract(payload);
/// var envelope = TaskEnvelope.FromRequest(request, payloadBytes);
///
/// // 接收方：还原任务元数据，按 Capability + Operation 对应契约反序列化 PayloadBytes
/// var taskId = new TaskId(envelope.TaskId);
/// var payload = DeserializeByCapabilityContract(envelope.PayloadBytes, envelope.Capability, envelope.Operation);
/// </code>
/// </example>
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

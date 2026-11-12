using MessagePack;

namespace Keystone.Core.Contracts;

/// <summary>
/// 跨域结果信封（DTO，[MessagePackObject] 源生成）：结果元数据 + 数据字节
/// （<see cref="DataBytes"/>，具体类型由能力域契约序列化）。
/// </summary>
[MessagePackObject]
public sealed record TaskResultEnvelope
{
    /// <summary>任务标识。</summary>
    [Key(0)]
    public Guid TaskId { get; init; }

    /// <summary>是否成功。</summary>
    [Key(1)]
    public bool Succeeded { get; init; }

    /// <summary>结果类型（Completed / Failed / Cancelled）。</summary>
    [Key(2)]
    public TaskResultType Type { get; init; }

    /// <summary>错误码（成功时为 null，取值见 ErrorCode 码表）。</summary>
    [Key(3)]
    public string? ErrorCode { get; init; }

    /// <summary>错误详情（可为 null）。</summary>
    [Key(4)]
    public string? ErrorDetail { get; init; }

    /// <summary>结果数据字节（具体类型由能力域契约序列化）。</summary>
    [Key(5)]
    public byte[]? DataBytes { get; init; }

    /// <summary>父任务标识（根任务为 null）。</summary>
    [Key(6)]
    public Guid? ParentTaskId { get; init; }

    /// <summary>从接口层结果构建信封。</summary>
    /// <param name="result">接口层结果。</param>
    /// <param name="dataBytes">已按能力域契约序列化的数据字节（不可为 null）。</param>
    /// <returns>跨域结果信封。</returns>
    public static TaskResultEnvelope FromResult(TaskResult result, byte[] dataBytes)
    {
        ArgumentNullException.ThrowIfNull(result);
        ArgumentNullException.ThrowIfNull(dataBytes);

        return new TaskResultEnvelope
        {
            TaskId = result.TaskId.Value,
            Succeeded = result.Succeeded,
            Type = result.Type,
            ErrorCode = result.ErrorCode,
            ErrorDetail = result.ErrorDetail,
            DataBytes = dataBytes,
        };
    }
}

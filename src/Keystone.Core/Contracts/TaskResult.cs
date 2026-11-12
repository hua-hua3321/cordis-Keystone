using Keystone.Core.Errors;

namespace Keystone.Core.Contracts;

/// <summary>
/// 任务结果（接口层形状，doc 06 §1）。<see cref="ErrorCode"/> 码表与
/// <see cref="KeystoneException.Code"/> 共用（M6，doc 12 §8）。
/// 跨域序列化使用 <see cref="TaskResultEnvelope"/>。
/// </summary>
/// <param name="TaskId">任务标识。</param>
/// <param name="Succeeded">是否成功。</param>
/// <param name="Type">结果类型（Completed / Failed / Cancelled）。</param>
/// <param name="Data">结果数据（仅成功时可能非 null）。</param>
/// <param name="ErrorCode">错误码（成功时为 null，取值见 ErrorCode 码表）。</param>
/// <param name="ErrorDetail">错误详情（可为 null）。</param>
public sealed record TaskResult(
    TaskId TaskId,
    bool Succeeded,
    TaskResultType Type,
    object? Data,
    string? ErrorCode,
    string? ErrorDetail)
{
    /// <summary>构造成功结果（Type=Completed，Succeeded=true）。</summary>
    /// <param name="taskId">任务标识。</param>
    /// <param name="data">可选结果数据。</param>
    /// <returns>成功结果（Succeeded = true，Type = Completed）。</returns>
    public static TaskResult Completed(TaskId taskId, object? data = null)
        => new(taskId, Succeeded: true, TaskResultType.Completed, data, null, null);

    /// <summary>构造失败结果（Type=Failed，携带错误码与可选详情）。</summary>
    /// <param name="taskId">任务标识。</param>
    /// <param name="errorCode">错误码（取值见 ErrorCode 码表）。</param>
    /// <param name="detail">可选错误详情。</param>
    /// <returns>失败结果（Succeeded = false，Type = Failed）。</returns>
    public static TaskResult Failed(TaskId taskId, string errorCode, string? detail = null)
        => new(taskId, Succeeded: false, TaskResultType.Failed, null, errorCode, detail);

    /// <summary>构造取消结果（Type=Cancelled，无数据与错误码）。</summary>
    /// <param name="taskId">任务标识。</param>
    /// <returns>取消结果（Succeeded = false，Type = Cancelled，无数据与错误码）。</returns>
    public static TaskResult Cancelled(TaskId taskId)
        => new(taskId, Succeeded: false, TaskResultType.Cancelled, null, null, null);
}

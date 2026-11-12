namespace Keystone.Core.Contracts;

/// <summary>任务结果类型（doc 06 §1）。</summary>
public enum TaskResultType
{
    /// <summary>任务成功完成：正常结束，结果数据见 TaskResult.Data。</summary>
    Completed = 0,
    /// <summary>任务失败：错误码与详情见 TaskResult.ErrorCode / ErrorDetail。</summary>
    Failed = 1,
    /// <summary>任务被取消：沿取消令牌传播终止，无结果数据。</summary>
    Cancelled = 2,
}

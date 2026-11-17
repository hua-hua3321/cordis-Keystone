namespace Keystone.Core.Contracts;

/// <summary>任务结果类型（doc 06 §1）。</summary>
/// <remarks>
/// <para><b>三态语义</b>：表达任务的三种终态，与 <see cref="TaskResult.Succeeded"/>
/// 一一对应——仅 <see cref="TaskResultType.Completed"/> 对应 true，Failed / Cancelled 均为 false；
/// 调用方应按本类型分流处理，而非只看 <see cref="TaskResult.Succeeded"/> 布尔值。</para>
/// <para><b>跨域承载</b>：接口层的 <see cref="TaskResult"/> 经 <see cref="TaskResultEnvelope"/>
/// 跨域传输时，本类型由信封 <see cref="TaskResultEnvelope.Type"/>（[Key(2)]）字段承载，
/// 取值语义与 <see cref="TaskResult.Type"/> 完全一致。</para>
/// </remarks>
public enum TaskResultType
{
    /// <summary>任务成功完成：正常结束，结果数据见 <see cref="TaskResult.Data"/>（唯一 Succeeded = true 的终态）。</summary>
    Completed = 0,
    /// <summary>任务失败：错误码与详情见 <see cref="TaskResult.ErrorCode" /> / <see cref="TaskResult.ErrorDetail"/>（不重试类分流见 ErrorCode 码表）。</summary>
    Failed = 1,
    /// <summary>任务被取消：沿取消令牌传播终止，无结果数据，亦无错误码。</summary>
    Cancelled = 2,
}

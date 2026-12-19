namespace Keystone.Core.Contracts;

/// <summary>
/// 任务标识（Value Object，doc 06 §3/§4）：全局唯一幂等键 + 跨域编排树的节点标识（ADR-0004）。
/// 层级关系由 <see cref="TaskRequest.ParentTaskId"/> 表达（父引用）；TaskId 自身保证唯一、可比较、可解析。
/// </summary>
/// <remarks>
/// <para><b>幂等键语义</b>：<see cref="Value"/> 是任务的全局唯一幂等键——同一逻辑任务无论被提交、重试
/// 还是跨域转发多少次，只要携带相同标识即视为同一任务；管道、编排与能力域据此去重、结果回放与安全重试。
/// 重试必须沿用原 TaskId，不得重新生成，否则将被识别为新任务而破坏幂等保证。</para>
/// <para><b>编排树节点语义</b>：多任务编排时每个 TaskId 是编排树中的一个节点，父子关系仅由
/// <see cref="TaskRequest.ParentTaskId"/> 单父引用表达；TaskId 自身不携带层级信息，
/// 只保证值相等性与可比较性，以支撑跨域排序、范围查询与树形追溯（ADR-0004）。</para>
/// </remarks>
/// <example>
/// <code>
/// // 生成根任务幂等键；重试沿用同一标识（同一 TaskId = 同一任务，去重与结果回放安全）
/// var rootId = TaskId.New();
/// var request = new TaskRequest(rootId, ParentTaskId: null, "docs", "read", payload, CancellationToken.None);
///
/// // 子任务仅换新标识，父引用由 ParentTaskId 表达（编排树节点关系不进 TaskId 自身）
/// var childId = TaskId.CreateChild();
/// var child = new TaskRequest(childId, rootId, "docs", "index", payload, CancellationToken.None);
///
/// // 跨域解析：Guid "D" 格式字符串 ⇄ TaskId
/// var parsed = TaskId.Parse(rootId.ToString());
/// </code>
/// </example>
/// <param name="Value">底层 Guid 值。</param>
public readonly record struct TaskId(Guid Value) : IComparable<TaskId>
{
    /// <summary>新建根任务标识（幂等键）。</summary>
    /// <returns>新建的根任务标识。</returns>
    public static TaskId New() => new(Guid.NewGuid());

    /// <summary>新建子任务标识（唯一性由 Guid 保证；父引用由调用方放入 ParentTaskId）。</summary>
    /// <returns>新建的子任务标识（唯一性由 Guid 保证）。</returns>
    public static TaskId CreateChild() => new(Guid.NewGuid());

    /// <summary>从字符串解析（Guid "D" 格式）。</summary>
    /// <param name="value">Guid D 格式字符串。</param>
    /// <returns>解析出的任务标识。</returns>
    public static TaskId Parse(string value)
    {
        ArgumentException.ThrowIfNullOrWhiteSpace(value);
        return new TaskId(Guid.Parse(value));
    }

    /// <summary>宽松解析，失败时返回 false 并输出默认值。</summary>
    /// <param name="value">待解析字符串（可为 null）。</param>
    /// <param name="id">解析成功时输出任务标识，失败时输出默认值。</param>
    /// <returns>解析成功返回 true，否则 false。</returns>
    public static bool TryParse(string? value, out TaskId id)
    {
        if (Guid.TryParse(value, out var guid))
        {
            id = new TaskId(guid);
            return true;
        }

        id = default;
        return false;
    }

    /// <summary>按底层 Guid 升序比较，供集合排序与范围比较。</summary>
    /// <param name="other">比较的另一任务标识。</param>
    /// <returns>按底层 Guid 升序约定的三态比较值。</returns>
    public int CompareTo(TaskId other) => Value.CompareTo(other.Value);

    /// <summary>小于比较（委托 CompareTo）。</summary>
    /// <param name="left">左操作数。</param>
    /// <param name="right">右操作数。</param>
    public static bool operator <(TaskId left, TaskId right)
    {
        return left.CompareTo(right) < 0;
    }

    /// <summary>小于等于比较（委托 CompareTo）。</summary>
    /// <param name="left">左操作数。</param>
    /// <param name="right">右操作数。</param>
    public static bool operator <=(TaskId left, TaskId right)
    {
        return left.CompareTo(right) <= 0;
    }

    /// <summary>大于比较（委托 CompareTo）。</summary>
    /// <param name="left">左操作数。</param>
    /// <param name="right">右操作数。</param>
    public static bool operator >(TaskId left, TaskId right)
    {
        return left.CompareTo(right) > 0;
    }

    /// <summary>大于等于比较（委托 CompareTo）。</summary>
    /// <param name="left">左操作数。</param>
    /// <param name="right">右操作数。</param>
    public static bool operator >=(TaskId left, TaskId right)
    {
        return left.CompareTo(right) >= 0;
    }

    /// <summary>以 Guid D 格式（36 字符连字符形式）输出。</summary>
    /// <returns>Guid D 格式字符串（36 字符）。</returns>
    public override string ToString() => Value.ToString("D");
}

namespace Keystone.Runtime.Events;

/// <summary>
/// volatile 配置变更事实（P73/ADR-0019）：精细通道（volatile-only 原地提交，实例不重建）
/// 发生后入审计流——排错时可回答"何时哪些配置字段被热调"（实例本地的 volatile-update
/// 事件对齐 Cordis loader/volatile-update，本仓以事实事件承载审计面）。
/// </summary>
public sealed record ConfigChangedFact(string EntryId, IReadOnlyList<string> ChangedKeys) : IFactEvent
{
    /// <summary>无任务关联（配置面非请求路径）。</summary>
    public Guid TaskId => Guid.Empty;

    /// <summary>条目 id（能力域事实维度）。</summary>
    public string? Capability => EntryId;

    public byte[]? Payload => null;

    /// <summary>尽力写（配置微调事实不阻塞提交链——ADR-0009 决策 3）。</summary>
    public bool Durable => false;
}

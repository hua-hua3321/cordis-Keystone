namespace Keystone.Runtime.Plugins.Config;

/// <summary>
/// volatile 配置字段订阅（P73/ADR-0019）：宿主为 schema 声明 volatile 的字段创建实例，
/// 注入插件 config dict 的对应槽位；插件初始化时订阅变更或读 Current。
/// 与 Cordis Volatile&lt;T&gt; 活引用的刻意偏离（批判性借鉴裁定）：显式事件订阅而非
/// 透明引用——类型安全、边界清晰、不误持失效引用；通知语义对齐（同值不通知、
/// 监听器异常隔离）。
/// </summary>
public interface IConfigSubscription<T>
{
    /// <summary>当前值。</summary>
    T Current { get; }

    /// <summary>订阅变更（值实际变化时回调；返回 disposer 解除订阅）。</summary>
    IDisposable OnChange(Action<T> handler);
}

/// <summary>宿主侧无类型更新面（精细通道经它就地提交新值）。</summary>
public interface IConfigSubscription
{
    /// <summary>提交新值：同值静默；变化则通知订阅者（异常隔离逐个分发）。</summary>
    void Update(object? newValue);
}

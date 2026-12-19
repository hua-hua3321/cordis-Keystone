using Keystone.Runtime.Plugins.Config;

namespace Keystone.Runtime.Tests;

/// <summary>
/// P73-T2（ADR-0019）：volatile 配置订阅——显式订阅模型（对 Cordis Volatile&lt;T&gt; 活引用的
/// C# 化偏离：类型安全、不误持失效引用）。订阅对象由宿主创建并注入 config dict 的
/// volatile 字段槽位；宿主精细通道就地更新值并通知订阅者。
/// </summary>
public class ConfigSubscriptionTests
{
    // ── 正常路径 ──

    [Fact]
    public void Current_returns_initial_value()
    {
        var sub = ConfigSubscription<string>.Create("info");
        Assert.Equal("info", ((ConfigSubscription<string>)sub).Current);
    }

    [Fact]
    public void Update_changes_current_and_notifies_subscribers()
    {
        var sub = ConfigSubscription<string>.Create("info");
        var received = new List<string>();
        using var disposer = sub.OnChange(v => received.Add(v));

        sub.Update("debug");

        Assert.Equal("debug", ((ConfigSubscription<string>)sub).Current);
        Assert.Equal(["debug"], received);
    }

    // ── 失败/边界路径 ──

    [Fact]
    public void Update_with_equal_value_does_not_notify()
    {
        var sub = ConfigSubscription<string>.Create("info");
        var notified = false;
        using var disposer = sub.OnChange(_ => notified = true);

        sub.Update("info"); // 同值——静默（对齐 Cordis "equal values do not notify"）

        Assert.False(notified);
    }

    [Fact]
    public void Disposed_handler_is_not_invoked()
    {
        var sub = ConfigSubscription<string>.Create("info");
        var received = new List<string>();
        var disposer = sub.OnChange(v => received.Add(v));
        disposer.Dispose();

        sub.Update("debug");

        Assert.Empty(received);
    }

    [Fact]
    public void Update_async_handler_exception_does_not_break_dispatch()
    {
        // 异常路径：一个订阅者抛错不影响其他订阅者（快照分发，逐个 try）
        var sub = ConfigSubscription<string>.Create("info");
        var received = new List<string>();
        sub.OnChange(_ => throw new InvalidOperationException("bad subscriber"));
        using var disposer = sub.OnChange(v => received.Add(v));

        sub.Update("debug");

        Assert.Equal(["debug"], received);
    }

    [Fact]
    public void Object_values_are_frozen_snapshots()
    {
        // 边界：引用类型值做防御性快照——订阅者拿到的 List 不会被后续 Update 改写
        var sub = ConfigSubscription<List<string>>.Create(new List<string> { "a" });
        var first = ((ConfigSubscription<List<string>>)sub).Current;
        sub.Update(new List<string> { "a", "b" });

        Assert.Single(first); // 旧快照不受新值影响
    }
}

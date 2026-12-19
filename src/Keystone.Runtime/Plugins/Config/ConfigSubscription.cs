namespace Keystone.Runtime.Plugins.Config;

/// <summary>线程安全实现（宿主线程调用 Update——锁保护）。</summary>
public sealed class ConfigSubscription<T> : IConfigSubscription<T>, IConfigSubscription
    where T : notnull
{
    private readonly Lock _lock = new();
    private T _value;
    private List<Action<T>> _handlers = [];

    private ConfigSubscription(T initial) => _value = initial;

    // CA1000：泛型静态工厂是刻意的公共 API——插件/测试按已知 T 创建（AOT 安全）；
    // 宿主类型擦除场景走 ConfigSubscriptionFactory（白名单 switch）。
    [System.Diagnostics.CodeAnalysis.SuppressMessage(
        "Design", "CA1000", Justification = "泛型静态工厂为公共 API（已知 T 的消费面），类型擦除走 Factory")]
    public static ConfigSubscription<T> Create(T initial) => new(initial);

    /// <inheritdoc />
    public T Current
    {
        get
        {
            lock (_lock)
            {
                return _value;
            }
        }
    }

    /// <inheritdoc />
    public IDisposable OnChange(Action<T> handler)
    {
        ArgumentNullException.ThrowIfNull(handler);
        lock (_lock)
        {
            _handlers = [.. _handlers, handler];
        }

        return new Unsubscriber(this, handler);
    }

    /// <inheritdoc />
    public void Update(object? newValue)
    {
        ArgumentNullException.ThrowIfNull(newValue);
        var typed = (T)newValue;
        List<Action<T>> handlers;
        lock (_lock)
        {
            if (Equals(_value, typed))
            {
                return; // 同值不通知（对齐 Cordis "equal values do not notify"）
            }

            _value = typed;
            handlers = _handlers;
        }

        foreach (var handler in handlers)
        {
            // 快照分发：监听器异常隔离（对齐 Cordis volatile-update 监听器异常被吞）。
            // CA1031：订阅者可抛任意异常——单个坏订阅者不得中断其他订阅者与宿主提交链
#pragma warning disable CA1031
            try
            {
                handler(typed);
            }
            catch (Exception)
            {
                // 吞掉：订阅者异常不应反噬配置提交链
            }
#pragma warning restore CA1031
        }
    }

    private sealed class Unsubscriber(ConfigSubscription<T> owner, Action<T> handler) : IDisposable
    {
        private int _disposed;

        public void Dispose()
        {
            if (Interlocked.Exchange(ref _disposed, 1) != 0)
            {
                return; // 恰一次（using 惯例重复 Dispose 安全）
            }

            lock (owner._lock)
            {
                owner._handlers.Remove(handler);
            }
        }
    }
}

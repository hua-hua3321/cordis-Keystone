namespace Keystone.Runtime.Plugins.Config;

/// <summary>
/// 类型白名单工厂（P73/ADR-0019；规则 0 AOT）：volatile 字段限纯数据标量类型——
/// 每个泛型实例化点编译期已知（IL3050 安全），拒绝函数/类实例/容器（对齐 Cordis
/// "volatile 值为纯数据快照"立场）。非白名单类型在 schema 声明期 fail-fast。
/// </summary>
public static class ConfigSubscriptionFactory
{
    /// <summary>按值的运行时类型创建订阅；白名单外抛 LifecycleLoadFailed 语义的参数错。</summary>
    public static Plugins.Config.IConfigSubscription For(object? value) => value switch
    {
        string v => ConfigSubscription<string>.Create(v),
        bool v => ConfigSubscription<bool>.Create(v),
        int v => ConfigSubscription<int>.Create(v),
        long v => ConfigSubscription<long>.Create(v),
        double v => ConfigSubscription<double>.Create(v),
        _ => throw new ArgumentException(
            $"volatile config field type '{value?.GetType().Name ?? "null"}' is not supported " +
            "(allowed: string/bool/int/long/double——纯数据标量，规则 0 AOT 白名单)", nameof(value)),
    };
}

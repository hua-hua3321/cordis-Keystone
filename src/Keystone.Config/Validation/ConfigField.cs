namespace Keystone.Config.Validation;

/// <summary>配置字段声明（08 §5：schema 声明 → 编译期校验 + 默认值补齐）。
/// P73（ADR-0019）：<see cref="Volatile"/> = 高频可调字段——变更走精细通道
/// （原地提交 + 显式订阅通知，不重建插件实例），对齐 Cordis loader 等价机制的
/// 判定面；C# 化偏离（显式订阅而非活引用）见 ADR。</summary>
public sealed record ConfigField(string Name, bool Required, object? Default)
{
    /// <summary>true = 该字段变更豁免于"是否有实质变更"判定（equalExceptVolatile）。</summary>
    public bool Volatile { get; init; }
}

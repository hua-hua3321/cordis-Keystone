namespace Keystone.Hosting;

/// <summary>观测环境档位（P76-A4）：预设默认值——Development 开箱即见，Production 静默。</summary>
public enum ObservabilityEnvironment
{
    /// <summary>开发（默认）：Console 导出开。</summary>
    Development,

    /// <summary>生产：Console 导出默认关（OTLP/事实事件承载观测）；显式赋值仍可覆盖。</summary>
    Production,
}


using Microsoft.Extensions.Configuration;

namespace Keystone.Core;

/// <summary>
/// 从 <c>keystone</c> 配置节解析出的框架设置（当前仅含两个可调时间窗，均可被配置覆盖）。
///
/// 编码纪律（禁止硬编码）：运行期可调值一律从这里取——配置缺失时用本类型内文档化的默认值兜底，
/// 配置存在时以配置为准（见 ADR-0013）。业务代码不得内嵌魔法值。
/// P71-T1 接线：宿主经 KeystoneHostOptions.FrameworkSettings 下传到 PluginRuntime（本类型真正生效）。
/// </summary>
public sealed record KeystoneSettings
{
    /// <summary>承载框架设置的配置节名称（配置根下的 <c>keystone</c> 节）。</summary>
    public const string SectionName = "keystone";

    /// <summary>
    /// 依赖门控插件在判定失败前，等待其声明服务就绪的最长时间。
    /// 默认 30 秒；keystone 节下的配置键 <c>DependencyWaitTimeout</c> 可覆盖该值。
    /// </summary>
    public TimeSpan DependencyWaitTimeout { get; init; } = TimeSpan.FromSeconds(30);

    /// <summary>
    /// 静默（优雅卸载）在强制释放前，等待在途工作收尾的最长时间。
    /// 默认 10 秒；keystone 节下的配置键 <c>QuiesceTimeout</c> 可覆盖该值。
    /// </summary>
    public TimeSpan QuiesceTimeout { get; init; } = TimeSpan.FromSeconds(10);

    /// <summary>
    /// 从 <c>keystone</c> 配置节绑定框架设置：节缺失时返回文档化默认值，
    /// 值格式非法时抛出异常（启动期 fail-fast），时间值按不变文化（InvariantCulture）解析。
    /// 手工绑定保证宿主 AOT 安全（doc 00 T9，规则 0 §5）；configuration-binder 源生成器留作后续选项。
    /// </summary>
    /// <param name="configuration">配置根（读取 keystone 节）。</param>
    /// <returns>绑定结果（节缺失时返回文档化默认值）。</returns>
    public static KeystoneSettings Bind(IConfiguration configuration)
    {
        ArgumentNullException.ThrowIfNull(configuration);
        var defaults = new KeystoneSettings();
        var section = configuration.GetSection(SectionName);
        if (!section.Exists())
        {
            return defaults;
        }

        return new KeystoneSettings
        {
            DependencyWaitTimeout = Parse(section, nameof(DependencyWaitTimeout), defaults.DependencyWaitTimeout),
            QuiesceTimeout = Parse(section, nameof(QuiesceTimeout), defaults.QuiesceTimeout),
        };
    }

    /// <summary>按不变文化（InvariantCulture）解析 TimeSpan 配置值（键缺失时回退默认值）。</summary>
    /// <param name="section">keystone 配置节。</param>
    /// <param name="key">配置键名。</param>
    /// <param name="fallback">键缺失时的回退值。</param>
    /// <returns>解析出的时间跨度或回退值。</returns>
    private static TimeSpan Parse(IConfigurationSection section, string key, TimeSpan fallback)
    {
        var raw = section[key];
        return raw is null ? fallback : TimeSpan.Parse(raw, System.Globalization.CultureInfo.InvariantCulture);
    }
}

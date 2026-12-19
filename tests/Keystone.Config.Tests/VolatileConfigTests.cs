using Keystone.Config.Validation;

namespace Keystone.Config.Tests;

/// <summary>
/// P73-T1（ADR-0019 方向，批判性借鉴裁定）：volatile 字段标记 + equalExceptVolatile 判等。
/// 借鉴 Cordis loader config/diff.ts 语义，但 C# 化：不引入活引用 API（用显式订阅，
/// 见 P73-T2），判等只服务于"是否走精细通道"的宿主内部决策。
/// </summary>
public class VolatileConfigTests
{
    private static ConfigSchema Schema() => new(
    [
        new ConfigField("root", Required: true, Default: null),
        new ConfigField("mode", Required: false, Default: "v1"),
        new ConfigField("level", Required: false, Default: "info") { Volatile = true },
    ]);

    // ── 正常路径：volatile 变化判等相等 ──

    [Fact]
    public void Volatile_only_change_is_equal_except_volatile()
    {
        var prev = new Dictionary<string, object?> { ["root"] = "/data", ["level"] = "info" };
        var next = new Dictionary<string, object?> { ["root"] = "/data", ["level"] = "debug" };

        Assert.True(Schema().EqualExceptVolatile(prev, next));
    }

    // ── 正常路径：普通字段变化判不等 ──

    [Fact]
    public void Ordinary_field_change_is_not_equal()
    {
        var prev = new Dictionary<string, object?> { ["root"] = "/data", ["mode"] = "v1" };
        var next = new Dictionary<string, object?> { ["root"] = "/data", ["mode"] = "v2" };

        Assert.False(Schema().EqualExceptVolatile(prev, next));
    }

    // ── 失败路径：volatile 与普通字段同时变化 → 不等（走常规通道） ──

    [Fact]
    public void Mixed_change_is_not_equal()
    {
        var prev = new Dictionary<string, object?> { ["root"] = "/data", ["level"] = "info" };
        var next = new Dictionary<string, object?> { ["root"] = "/other", ["level"] = "debug" };

        Assert.False(Schema().EqualExceptVolatile(prev, next));
    }

    // ── 边界：新增/删除的 volatile 字段 ──

    [Fact]
    public void Volatile_field_added_or_removed_is_equal()
    {
        var schema = Schema();
        var prev = new Dictionary<string, object?> { ["root"] = "/data" };
        var nextWithVolatile = new Dictionary<string, object?> { ["root"] = "/data", ["level"] = "debug" };
        var nextWithout = new Dictionary<string, object?> { ["root"] = "/data" };

        Assert.True(schema.EqualExceptVolatile(prev, nextWithVolatile));
        Assert.True(schema.EqualExceptVolatile(nextWithVolatile, prev));
        Assert.True(schema.EqualExceptVolatile(prev, nextWithout)); // 无差异
    }

    // ── 边界：volatile 新增时普通字段缺省值生效 → 普通有效值仍相等 ──

    [Fact]
    public void Missing_ordinary_field_compares_as_default()
    {
        var schema = Schema();
        var prev = new Dictionary<string, object?> { ["root"] = "/data" };
        var next = new Dictionary<string, object?> { ["root"] = "/data", ["level"] = "debug" };

        // mode 缺省两侧都按 default "v1" 比——普通有效值不变
        Assert.True(schema.EqualExceptVolatile(prev, next));
    }

    // ── 异常路径：null / 非 schema volatile 字段严格比较 ──

    [Fact]
    public void Null_inputs_are_handled()
    {
        var schema = Schema();
        var full = new Dictionary<string, object?> { ["root"] = "/data" };

        Assert.False(schema.EqualExceptVolatile(full, null));
        Assert.False(schema.EqualExceptVolatile(null, full));
        Assert.True(schema.EqualExceptVolatile(null, null));
    }

    [Fact]
    public void Non_volatile_unknown_keys_compare_strictly()
    {
        var schema = Schema();
        var prev = new Dictionary<string, object?> { ["root"] = "/data", ["custom"] = 1 };
        var next = new Dictionary<string, object?> { ["root"] = "/data", ["custom"] = 2 };

        Assert.False(schema.EqualExceptVolatile(prev, next)); // 非 schema 字段不豁免
    }
}

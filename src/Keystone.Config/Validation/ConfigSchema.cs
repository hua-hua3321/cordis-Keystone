namespace Keystone.Config.Validation;

/// <summary>
/// 声明式配置 schema（P6 基础实现；P11 SDK 增强为源生成器形式）：
/// 必填缺失 + 未知字段 fail-fast；默认值补齐。
/// </summary>
public sealed class ConfigSchema
{
    private readonly IReadOnlyList<ConfigField> _fields;

    /// <summary>P73（ADR-0019）：volatile 字段名集合（宿主注入订阅槽位用；空集 = 无声明零开销）。</summary>
    public IReadOnlyList<string> VolatileFieldNames { get; }

    public ConfigSchema(IReadOnlyList<ConfigField> fields)
    {
        ArgumentNullException.ThrowIfNull(fields);
        _fields = fields;
        VolatileFieldNames = [.. fields.Where(f => f.Volatile).Select(f => f.Name)];
    }

    public ValidationResult Validate(object? raw)
    {
        if (raw is not Dictionary<string, object?> map)
        {
            return new ValidationResult(false, ["config must be a mapping"]);
        }

        var errors = new List<string>();
        foreach (var field in _fields)
        {
            if (field.Required && !map.ContainsKey(field.Name))
            {
                errors.Add($"missing required field '{field.Name}'");
            }
        }

        foreach (var key in map.Keys)
        {
            if (_fields.All(f => !string.Equals(f.Name, key, StringComparison.Ordinal)))
            {
                errors.Add($"unknown field '{key}'");
            }
        }

        return errors.Count == 0 ? ValidationResult.Ok : new ValidationResult(false, errors);
    }

    /// <summary>
    /// P73（ADR-0019）：volatile 豁免判等——两侧 raw config 在"普通（非 volatile）有效值"
    /// 维度是否相等。缺省字段按 schema default 参与比较（对齐 Cordis loader config/diff.ts
    /// 的 absent-as-default 规则）；schema 外字段严格比较（不豁免）；volatile-only 差异 = 相等。
    /// 宿主据此决定走精细通道还是常规原地更新。
    /// </summary>
    public bool EqualExceptVolatile(
        IReadOnlyDictionary<string, object?>? previous, IReadOnlyDictionary<string, object?>? next)
    {
        if (previous is null && next is null)
        {
            return true;
        }

        if (previous is null || next is null)
        {
            return false;
        }

        var fieldsByName = new Dictionary<string, ConfigField>(StringComparer.Ordinal);
        foreach (var field in _fields)
        {
            fieldsByName[field.Name] = field;
        }

        var volatileNames = new HashSet<string>(
            _fields.Where(f => f.Volatile).Select(f => f.Name), StringComparer.Ordinal);

        // 全键并集：schema 内字段按缺省补齐比较，schema 外字段按实际值严格比较
        var allKeys = new HashSet<string>(previous.Keys, StringComparer.Ordinal);
        foreach (var key in next.Keys)
        {
            allKeys.Add(key);
        }

        foreach (var key in allKeys)
        {
            if (volatileNames.Contains(key))
            {
                continue; // volatile 字段豁免
            }

            var defaultValue = fieldsByName.TryGetValue(key, out var field) ? field.Default : null;
            var hasPrev = previous.TryGetValue(key, out var prevValue);
            var hasNext = next.TryGetValue(key, out var nextValue);
            // 缺省字段按 schema default 比较（两侧缺省 = 相等）
            var effectivePrev = hasPrev ? prevValue : defaultValue;
            var effectiveNext = hasNext ? nextValue : defaultValue;
            if (!Equals(effectivePrev, effectiveNext))
            {
                return false;
            }
        }

        return true;
    }

    public object? ApplyDefaults(object? raw)
    {
        if (raw is not Dictionary<string, object?> map)
        {
            return raw;
        }

        var result = new Dictionary<string, object?>(map, StringComparer.Ordinal);
        foreach (var field in _fields)
        {
            if (!result.ContainsKey(field.Name) && field.Default is not null)
            {
                result[field.Name] = field.Default;
            }
        }

        return result;
    }
}

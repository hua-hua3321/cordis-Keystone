using Keystone.Core.Errors;
using Keystone.Config.Entries;

namespace Keystone.Config.Tests;

/// <summary>
/// P75（ADR-0019 小项批，借鉴 Cordis loader rc.9 配置错误定位语义）：
/// YAML 解析失败异常消息携带行号——排错可用性（用户裁定借鉴项 9）。
/// </summary>
public class EntryParserErrorPositionTests
{
    [Theory]
    [InlineData("mode: v1\n  bad_indent: 1\n", 2)]   // 缩进错（第 2 行）
    [InlineData("a: [unclosed\n", 2)]                 // 流未闭合（第 1 行）
    public void Malformed_yaml_error_includes_line_number(string yaml, int expectedLine)
    {
        var ex = Assert.Throws<KeystoneException>(() => EntryParser.Parse(yaml));

        Assert.Contains($"line {expectedLine}", ex.Message, StringComparison.OrdinalIgnoreCase);
    }

    [Fact]
    public void Valid_yaml_still_parses()
    {
        var entries = EntryParser.Parse("- id: a\n  name: ./a\n");
        Assert.Single(entries);
    }
}

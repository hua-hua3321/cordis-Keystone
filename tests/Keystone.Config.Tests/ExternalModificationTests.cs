using Keystone.Config.Entries;
using Keystone.Config.Persistence;

namespace Keystone.Config.Tests;

/// <summary>
/// P75（ADR-0019 小项批，借鉴 Cordis include 1.1.1 reconcile 语义的最小子集）：
/// 写回前检测外部修改——框架写入后被外部（编辑器/其他进程）改动时，file-wins：
/// 跳过本次框架写回（保留外部内容）+ OnExternalModification 告警（嵌入方接日志/reload 吸收）。
/// 完整 journal/CAS 不引入（批判性借鉴：单进程场景防抖+串行化已足够，只补冲突检测面）。
/// </summary>
public class ExternalModificationTests : IDisposable
{
    private readonly string _path = Path.Combine(Path.GetTempPath(), $"cfw-ext-{Guid.NewGuid():N}.yaml");

    private static IReadOnlyList<EntryOptions> Entries(string mode) =>
    [
        new EntryOptions { Id = "a", Name = "./a", Config = new Dictionary<string, object?> { ["mode"] = mode } },
    ];

    [Fact]
    public async Task Consecutive_writes_without_external_change_apply_normally()
    {
        using var writer = new ConfigFileWriter(_path);
        var externalDetected = false;
        writer.OnExternalModification = () => externalDetected = true;

        await writer.WriteAsync(Entries("v1"));
        await writer.WriteAsync(Entries("v2"));

        Assert.False(externalDetected);
        Assert.Contains("v2", File.ReadAllText(_path), StringComparison.Ordinal);
    }

    [Fact]
    public async Task External_modification_wins_and_skips_framework_write()
    {
        using var writer = new ConfigFileWriter(_path);
        var externalDetected = false;
        writer.OnExternalModification = () => externalDetected = true;

        await writer.WriteAsync(Entries("v1"));
        File.WriteAllText(_path, "# external edit\n- id: manual\n"); // 模拟外部编辑
        await writer.WriteAsync(Entries("v2"));

        // file-wins：外部内容保留，框架写回被跳过
        Assert.True(externalDetected, "外部修改应触发 OnExternalModification");
        Assert.Contains("external edit", File.ReadAllText(_path), StringComparison.Ordinal);
        Assert.DoesNotContain("v2", File.ReadAllText(_path), StringComparison.Ordinal);
    }

    [Fact]
    public async Task First_write_to_missing_file_applies_normally()
    {
        using var writer = new ConfigFileWriter(_path);
        var externalDetected = false;
        writer.OnExternalModification = () => externalDetected = true;

        await writer.WriteAsync(Entries("v1"));

        Assert.False(externalDetected);
        Assert.Contains("v1", File.ReadAllText(_path), StringComparison.Ordinal);
    }

    public void Dispose()
    {
        if (File.Exists(_path))
        {
            File.Delete(_path);
        }

        GC.SuppressFinalize(this);
    }
}

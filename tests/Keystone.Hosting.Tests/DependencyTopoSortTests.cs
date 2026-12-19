namespace Keystone.Hosting.Tests;

/// <summary>
/// P74（ADR-0019 批判性借鉴第二批，借鉴 Cordis rc.11 服务依赖等待语义的 C# 化）：
/// 关闭顺序按依赖拓扑——消费者（inject）先卸，提供者（provides）后卸，同层并行。
/// C# 化偏离：静态拓扑排序 vs 上游运行时 dependents 等待——无死锁风险、顺序可预测。
/// 数据源：EntryOptions.Inject × manifest.Provides（纯树面，无需运行时发现层）。
/// </summary>
public class DependencyTopoSortTests
{
    private static (string Id, IReadOnlyList<string> Inject, IReadOnlyList<string> Provides) Node(
        string id, string[] inject, string[] provides) => (id, inject, provides);

    // ── 正常路径：消费先于提供 ──

    [Fact]
    public void Consumer_sorts_before_provider()
    {
        // consumer 注入 svc，provider 提供 svc
        var nodes = new[]
        {
            Node("consumer", ["svc"], []),
            Node("provider", [], ["svc"]),
        };

        var layers = DependencyOrder.Layers(nodes);

        Assert.Equal(2, layers.Count);
        Assert.Equal(["consumer"], layers[0]);
        Assert.Equal(["provider"], layers[1]);
    }

    // ── 边界：无依赖全并行（单层） ──

    [Fact]
    public void Independent_nodes_form_single_layer()
    {
        var nodes = new[]
        {
            Node("a", [], ["x"]),
            Node("b", [], ["y"]),
            Node("c", ["z"], []),
        };

        var layers = DependencyOrder.Layers(nodes);

        Assert.Single(layers);
        Assert.Equal(3, layers[0].Count);
    }

    // ── 边界：链式依赖分层 ──

    [Fact]
    public void Chain_produces_three_layers()
    {
        // c → b → a（c inject s1；b inject s2 + provides s1；a provides s2）
        var nodes = new[]
        {
            Node("a", [], ["s2"]),
            Node("b", ["s2"], ["s1"]),
            Node("c", ["s1"], []),
        };

        var layers = DependencyOrder.Layers(nodes);

        Assert.Equal(3, layers.Count);
        Assert.Equal(["c"], layers[0]);
        Assert.Equal(["b"], layers[1]);
        Assert.Equal(["a"], layers[2]);
    }

    // ── 失败路径：环依赖不死锁（环内并行兜底同层） ──

    [Fact]
    public void Cycle_does_not_deadlock_and_remains_covered()
    {
        // a ⇄ b 环：兜底放同层（全节点必须出现——不丢任何插件）
        var nodes = new[]
        {
            Node("a", ["sb"], ["sa"]),
            Node("b", ["sa"], ["sb"]),
        };

        var layers = DependencyOrder.Layers(nodes);

        Assert.Single(layers); // 环兜底同层并行
        Assert.Equal(2, layers[0].Count);
    }

    // ── P76-A2：FindCycle 环成员路径 ──

    [Fact]
    public void FindCycle_reports_both_members_of_mutual_cycle()
    {
        var nodes = new List<(string Id, IReadOnlyList<string> Inject, IReadOnlyList<string> Provides)>
        {
            ("a", ["sb"], ["sa"]),
            ("b", ["sa"], ["sb"]),
        };

        var cycle = DependencyOrder.FindCycle(nodes);

        Assert.Equal(2, cycle.Count);
        Assert.Contains("a", cycle);
        Assert.Contains("b", cycle);
    }

    // ── 异常路径：inject 引用不存在的服务 → 无边（不猜） ──

    [Fact]
    public void Inject_without_provider_has_no_edge()
    {
        var nodes = new[]
        {
            Node("a", ["ghost"], []),
            Node("b", [], ["unrelated"]),
        };

        var layers = DependencyOrder.Layers(nodes);

        Assert.Single(layers);
    }
}

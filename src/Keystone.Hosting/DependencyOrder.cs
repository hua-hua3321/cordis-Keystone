using Keystone.Config.Entries;

namespace Keystone.Hosting;

/// <summary>
/// 插件卸载依赖拓扑排序（P74/ADR-0019，借鉴 Cordis rc.11 服务依赖等待语义的 C# 化）：
/// 消费者（Inject 命中提供者 Provides）先卸，提供者后卸，同层并行。
/// 刻意偏离上游：静态排序 vs 运行时 dependents 等待——无死锁风险、顺序可预测、
/// 环依赖兜底同层（全节点覆盖不丢失）。纯树面数据（Inject × Provides），无需运行时发现层。
/// </summary>
internal static class DependencyOrder
{
    /// <summary>
    /// 分层卸载顺序：layers[i] 内并行卸载，全部完成再进入 layers[i+1]。
    /// </summary>
    /// <param name="nodes">(id, inject 服务名, provides 服务名) 列表。</param>
    public static IReadOnlyList<IReadOnlyList<string>> Layers(
        IReadOnlyList<(string Id, IReadOnlyList<string> Inject, IReadOnlyList<string> Provides)> nodes)
    {
        // consumersOf[provider] = 依赖它的消费者列表——卸载就绪条件：依赖我的消费者都已卸
        var consumersOf = new Dictionary<string, List<string>>(StringComparer.Ordinal);
        foreach (var node in nodes)
        {
            consumersOf[node.Id] = [];
        }

        var providesIndex = new Dictionary<string, string>(StringComparer.Ordinal);
        foreach (var (_, _, provides) in nodes)
        {
            foreach (var service in provides)
            {
                // 同名服务多提供者：首个 wins（卸载顺序对重复提供面不敏感——服务已由发现层单一投影）
                var provider = nodes.First(n => n.Provides.Contains(service, StringComparer.Ordinal)).Id;
                providesIndex.TryAdd(service, provider);
            }
        }

        foreach (var (id, inject, _) in nodes)
        {
            foreach (var service in inject)
            {
                if (providesIndex.TryGetValue(service, out var providerId)
                    && !string.Equals(providerId, id, StringComparison.Ordinal)
                    && !consumersOf[providerId].Contains(id, StringComparer.Ordinal))
                {
                    consumersOf[providerId].Add(id);
                }
            }
        }

        // Kahn 分层：每层 = 当前入度 0 集合；剩余环节点兜底并入末层（全节点覆盖）
        var remaining = nodes.Select(n => n.Id).ToHashSet(StringComparer.Ordinal);
        var layers = new List<IReadOnlyList<string>>();
        while (remaining.Count > 0)
        {
            var layer = remaining
                .Where(id => consumersOf[id].All(c => !remaining.Contains(c, StringComparer.Ordinal)))
                .OrderBy(id => id, StringComparer.Ordinal)
                .ToList();
            if (layer.Count == 0)
            {
                layer = [.. remaining.OrderBy(id => id, StringComparer.Ordinal)]; // 环兜底
            }

            layers.Add(layer);
            foreach (var id in layer)
            {
                remaining.Remove(id);
            }
        }

        return layers;
    }

    /// <summary>
    /// 环检测（P76-A2）：返回环成员列表（空 = 无环）。启动期 fail-fast 用——
    /// 环依赖不再等运行时门控超时（30s 形态）才暴露。disabled 条目由调用方剔除（豁免）。
    /// </summary>
    public static IReadOnlyList<string> FindCycle(
        IReadOnlyList<(string Id, IReadOnlyList<string> Inject, IReadOnlyList<string> Provides)> nodes)
    {
        var providesIndex = new Dictionary<string, string>(StringComparer.Ordinal);
        foreach (var (_, _, provides) in nodes)
        {
            foreach (var service in provides)
            {
                var provider = nodes.First(n => n.Provides.Contains(service, StringComparer.Ordinal)).Id;
                providesIndex.TryAdd(service, provider);
            }
        }

        // 依赖边（启动方向）：id 依赖 provider（id 在 provider 之后启动）
        var dependsOn = nodes.ToDictionary(
            n => n.Id,
            n => n.Inject
                .Where(providesIndex.ContainsKey)
                .Select(s => providesIndex[s])
                .Where(p => !string.Equals(p, n.Id, StringComparison.Ordinal))
                .Distinct(StringComparer.Ordinal)
                .ToList(),
            StringComparer.Ordinal);

        // DFS 三色标记找环
        var state = nodes.ToDictionary(n => n.Id, _ => 0, StringComparer.Ordinal); // 0=未访 1=在栈 2=完成
        var stack = new List<string>();
        foreach (var node in nodes)
        {
            if (state[node.Id] == 0)
            {
                var cycle = VisitCycle(node.Id, dependsOn, state, stack);
                if (cycle is not null)
                {
                    return cycle;
                }
            }
        }

        return [];
    }

    /// <summary>DFS 递归访问（三色标记）：返回环路径（栈中 dep→当前）或 null。</summary>
    private static List<string>? VisitCycle(string id, Dictionary<string, List<string>> edges,
        Dictionary<string, int> state, List<string> stack)
    {
        state[id] = 1;
        stack.Add(id);
        foreach (var dep in edges.GetValueOrDefault(id, []))
        {
            if (state.GetValueOrDefault(dep) == 1)
            {
                // 环 = 栈中从 dep 到当前
                var start = stack.IndexOf(dep);
                return stack.GetRange(start, stack.Count - start);
            }

            if (state.GetValueOrDefault(dep) == 0)
            {
                var cycle = VisitCycle(dep, edges, state, stack);
                if (cycle is not null)
                {
                    return cycle;
                }
            }
        }

        state[id] = 2;
        stack.RemoveAt(stack.Count - 1);
        return null;
    }

    /// <summary>宿主接线：从配置树构建排序输入（Inject 条目声明 × manifest Provides 声明）。</summary>
    public static IReadOnlyList<IReadOnlyList<string>> LayersFromTree(
        IReadOnlyList<EntryOptions> tree,
        Func<EntryOptions, IReadOnlyList<string>> providesOf)
    {
        var nodes = tree
            .Where(e => !string.IsNullOrWhiteSpace(e.Id))
            .Select(e => (Id: e.Id!, Inject: e.Inject ?? [], Provides: providesOf(e)))
            .ToList();
        return Layers(nodes);
    }
}

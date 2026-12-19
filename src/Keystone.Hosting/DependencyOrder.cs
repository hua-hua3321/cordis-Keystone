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

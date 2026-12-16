from __future__ import annotations

from collections import defaultdict

from app.workflow.models import WorkflowGraph


def validate_workflow_graph(graph: WorkflowGraph) -> list[list[str]]:
    """Validate workflow graph integrity and acyclicity via Kahn's algorithm; return topological layers."""
    if not graph.nodes:
        raise ValueError("工作流至少需要包含 1 个节点")

    node_ids: set[str] = set()
    for node in graph.nodes:
        if node.id in node_ids:
            raise ValueError(f"存在重复的节点 ID：{node.id}")
        node_ids.add(node.id)

    adj: dict[str, list[str]] = defaultdict(list)
    indeg: dict[str, int] = {nid: 0 for nid in node_ids}
    seen_edge_ids: set[str] = set()
    seen_edges: set[tuple[str, str, str]] = set()

    for edge in graph.edges:
        if edge.id in seen_edge_ids:
            raise ValueError(f"存在重复的连线 ID：{edge.id}")
        seen_edge_ids.add(edge.id)
        if edge.source not in node_ids:
            raise ValueError(f"连线起点节点不存在：{edge.source}")
        if edge.target not in node_ids:
            raise ValueError(f"连线终点节点不存在：{edge.target}")
        if edge.source == edge.target:
            raise ValueError(f"工作流不允许自环连线：{edge.source} -> {edge.target}")
        sig = (edge.source, edge.target, edge.source_handle or "")
        if sig in seen_edges:
            continue
        seen_edges.add(sig)
        adj[edge.source].append(edge.target)
        indeg[edge.target] += 1

    # Kahn topological layering (deterministic order within each layer)
    node_order = {n.id: idx for idx, n in enumerate(graph.nodes)}
    current_layer = sorted([nid for nid, deg in indeg.items() if deg == 0], key=lambda x: node_order[x])
    layers: list[list[str]] = []
    visited = 0

    while current_layer:
        layers.append(current_layer)
        visited += len(current_layer)
        next_candidates: list[str] = []
        for u in current_layer:
            for v in adj[u]:
                indeg[v] -= 1
                if indeg[v] == 0:
                    next_candidates.append(v)
        current_layer = sorted(next_candidates, key=lambda x: node_order[x])

    if visited != len(node_ids):
        raise ValueError("工作流存在环路（Cycle），仅支持严格有向无环图（DAG）")

    return layers

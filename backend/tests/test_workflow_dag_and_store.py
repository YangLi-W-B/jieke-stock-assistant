from pathlib import Path

import pytest

from app.core.crypto import SecretBox
from app.storage.sqlite import SQLiteStore
from app.workflow.dag import validate_workflow_graph
from app.workflow.models import WorkflowEdge, WorkflowGraph, WorkflowNode
from app.workflow.store import WorkflowStore
from app.workflow.templates import PRESET_WORKFLOW_TEMPLATES


@pytest.mark.asyncio
async def test_dag_validation_layers_cycle_rejection_and_store_templates(tmp_path: Path) -> None:
    g = WorkflowGraph(
        nodes=[
            WorkflowNode(id="t1", type="trigger", label="触发", position={"x": 0, "y": 0}, config={}),
            WorkflowNode(id="a1", type="data_fetch", label="大盘", position={"x": 200, "y": 0}, config={"datasets": ["market_overview"]}),
            WorkflowNode(id="a2", type="data_fetch", label="龙虎榜", position={"x": 200, "y": 120}, config={"datasets": ["lhb"]}),
            WorkflowNode(id="out", type="output_notify", label="归档", position={"x": 420, "y": 60}, config={"archive_report": True}),
        ],
        edges=[
            WorkflowEdge(id="e1", source="t1", target="a1"),
            WorkflowEdge(id="e2", source="t1", target="a2"),
            WorkflowEdge(id="e3", source="a1", target="out"),
            WorkflowEdge(id="e4", source="a2", target="out"),
        ],
    )
    layers = validate_workflow_graph(g)
    assert layers[0] == ["t1"]
    assert set(layers[1]) == {"a1", "a2"}
    assert layers[2] == ["out"]

    # Cyclic graph MUST raise ValueError
    cyclic = WorkflowGraph(
        nodes=[
            WorkflowNode(id="n1", type="transform", label="N1", position={"x": 0, "y": 0}, config={}),
            WorkflowNode(id="n2", type="transform", label="N2", position={"x": 100, "y": 0}, config={}),
        ],
        edges=[
            WorkflowEdge(id="e1", source="n1", target="n2"),
            WorkflowEdge(id="e2", source="n2", target="n1"),
        ],
    )
    with pytest.raises(ValueError, match="环"):
        validate_workflow_graph(cyclic)

    # Dangling edge endpoint MUST raise ValueError
    dangling = WorkflowGraph(
        nodes=[WorkflowNode(id="n1", type="trigger", label="N1", position={"x": 0, "y": 0}, config={})],
        edges=[WorkflowEdge(id="e1", source="n1", target="missing_node")],
    )
    with pytest.raises(ValueError, match="不存在"):
        validate_workflow_graph(dangling)

    # All 3 built-in templates validate cleanly and seed into SQLite
    for tpl in PRESET_WORKFLOW_TEMPLATES:
        assert len(validate_workflow_graph(WorkflowGraph.model_validate(tpl["graph"]))) >= 3

    sqlite = SQLiteStore(tmp_path / "app.db", SecretBox("secret"))
    await sqlite.init_db()
    store = WorkflowStore(sqlite.session_factory)
    await store.seed_templates(PRESET_WORKFLOW_TEMPLATES)
    items = await store.list_workflows()
    assert len(items) == 3
    assert {w.workflow_id for w in items} == {
        "tpl_pre_market_brief",
        "tpl_intraday_anomaly_attr",
        "tpl_post_market_review",
    }
    await sqlite.close()

from __future__ import annotations

from datetime import datetime
from typing import Any, Literal, Optional

from pydantic import BaseModel, Field

WorkflowNodeType = Literal[
    "trigger",
    "data_fetch",
    "screener",
    "agent",
    "condition",
    "transform",
    "output_notify",
]
WorkflowRunStatus = Literal["PENDING", "RUNNING", "COMPLETED", "FAILED", "CANCELLED"]
NodeStatus = Literal["IDLE", "RUNNING", "COMPLETED", "SKIPPED", "FAILED", "CANCELLED"]


class WorkflowNode(BaseModel):
    id: str = Field(min_length=1, max_length=64)
    type: WorkflowNodeType
    label: str = Field(min_length=1, max_length=120)
    position: dict[str, float] = Field(default_factory=lambda: {"x": 0.0, "y": 0.0})
    config: dict[str, Any] = Field(default_factory=dict)


class WorkflowEdge(BaseModel):
    id: str = Field(min_length=1, max_length=80)
    source: str
    target: str
    source_handle: Optional[str] = None
    label: str = ""


class WorkflowGraph(BaseModel):
    nodes: list[WorkflowNode] = Field(default_factory=list)
    edges: list[WorkflowEdge] = Field(default_factory=list)


class WorkflowRecord(BaseModel):
    workflow_id: str
    name: str
    description: str = ""
    category: str = "custom"
    is_template: bool = False
    graph: WorkflowGraph = Field(default_factory=WorkflowGraph)
    version: int = 1
    created_at: datetime
    updated_at: datetime


class NodeExecutionState(BaseModel):
    node_id: str
    node_type: WorkflowNodeType
    label: str
    status: NodeStatus = "IDLE"
    started_at: Optional[str] = None
    finished_at: Optional[str] = None
    duration_ms: int = 0
    input_summary: str = ""
    output_text: str = ""
    output_data: dict[str, Any] = Field(default_factory=dict)
    error: str = ""


class WorkflowRunRecord(BaseModel):
    run_id: str
    workflow_id: str
    workflow_name: str = ""
    trigger_source: str = "manual"
    trigger_input: dict[str, Any] = Field(default_factory=dict)
    status: WorkflowRunStatus = "PENDING"
    node_states: dict[str, NodeExecutionState] = Field(default_factory=dict)
    final_output: str = ""
    report_id: Optional[str] = None
    error: str = ""
    created_at: datetime
    completed_at: Optional[datetime] = None


class WorkflowReportRecord(BaseModel):
    report_id: str
    workflow_id: str
    run_id: str
    title: str
    category: str = "research"
    summary: str = ""
    content_markdown: str = ""
    related_codes: list[str] = Field(default_factory=list)
    created_at: datetime

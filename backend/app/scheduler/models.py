from __future__ import annotations

from datetime import datetime
from typing import Any, Literal, Optional

from pydantic import BaseModel, Field

JobType = Literal["DATA_SYNC", "SCREENER_SCAN", "WORKFLOW_RUN"]
CalendarMode = Literal["TRADING_DAY_ONLY", "CALENDAR_DAY", "WEEKLY_REVIEW"]
SchedulerRunStatus = Literal["RUNNING", "COMPLETED", "FAILED"]


class ScheduledJobRecord(BaseModel):
    job_id: str
    name: str
    description: str = ""
    job_type: JobType
    cron_expr: str
    calendar_mode: CalendarMode = "TRADING_DAY_ONLY"
    config: dict[str, Any] = Field(default_factory=dict)
    enabled: bool = True
    is_preset: bool = False
    max_retries: int = 1
    next_run_at: Optional[str] = None
    last_run_at: Optional[str] = None
    last_status: Optional[str] = None
    last_summary: str = ""
    created_at: datetime
    updated_at: datetime


class SchedulerRunRecord(BaseModel):
    run_id: str
    job_id: str
    job_name: str
    job_type: JobType
    trigger_mode: Literal["schedule", "manual"] = "schedule"
    status: SchedulerRunStatus = "COMPLETED"
    attempts: int = 1
    duration_ms: int = 0
    summary: str = ""
    error: str = ""
    started_at: datetime
    finished_at: Optional[datetime] = None


class ScreenerSnapshotRecord(BaseModel):
    snapshot_id: str
    trade_date: str
    strategy_id: str
    strategy_name: str
    candidate_count: int = 0
    candidates: list[dict[str, Any]] = Field(default_factory=list)
    created_at: datetime

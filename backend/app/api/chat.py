from __future__ import annotations

from typing import Any, Literal, Optional

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel

from app.ai.llm_gateway import LlmUnavailableError
from app.api.deps import AppContainer, get_container, verify_access_token

router = APIRouter(tags=["chat"], dependencies=[Depends(verify_access_token)])


class CreateSessionRequest(BaseModel):
    title: str = "新投研会话"
    agent_id: str = "master"
    compaction_anchor: str = ""


class UpdateSessionRequest(BaseModel):
    title: Optional[str] = None
    agent_id: Optional[str] = None


RenameSessionRequest = UpdateSessionRequest


class SendMessageRequest(BaseModel):
    content: str
    page_title: Optional[str] = None
    active_stock_code: Optional[str] = None
    active_stock_name: Optional[str] = None
    agent_id: Optional[str] = None
    run_id: Optional[str] = None


class MarketAnalysisRequest(BaseModel):
    focus: str = ""
    agent_id: Optional[str] = None
    run_id: Optional[str] = None


class StockReportRequest(BaseModel):
    mode: Literal["full", "financial", "news"] = "full"
    agent_id: Optional[str] = None
    run_id: Optional[str] = None


class PanelAnalysisRequest(BaseModel):
    target_type: Literal["stock", "market"] = "stock"
    ts_code: Optional[str] = None
    question: str = ""
    style_agent_ids: Optional[list[str]] = None
    include_verdict: bool = True
    session_id: Optional[str] = None
    run_id: Optional[str] = None


@router.get("/api/chat/sessions")
async def list_sessions(
    search: str = Query(default=""),
    limit: int = Query(default=50, ge=1, le=200),
    c: AppContainer = Depends(get_container),
) -> dict[str, Any]:
    return {"items": await c.sqlite.list_chat_sessions(search=search, limit=limit)}


@router.post("/api/chat/sessions")
async def create_session(
    body: CreateSessionRequest,
    c: AppContainer = Depends(get_container),
) -> dict[str, Any]:
    return await c.sqlite.create_chat_session(
        title=body.title,
        agent_id=body.agent_id,
        compaction_anchor=body.compaction_anchor,
    )


@router.get("/api/chat/sessions/{session_id}")
async def get_session(session_id: str, c: AppContainer = Depends(get_container)) -> dict[str, Any]:
    detail = await c.chat_service.get_session_detail(session_id)
    if detail is None:
        raise HTTPException(status_code=404, detail=f"Session {session_id} not found")
    return detail


@router.patch("/api/chat/sessions/{session_id}")
async def update_session(
    session_id: str,
    body: UpdateSessionRequest,
    c: AppContainer = Depends(get_container),
) -> dict[str, Any]:
    clean_title = body.title.strip() if body.title is not None else ""
    clean_agent_id = body.agent_id.strip() if body.agent_id is not None else ""
    if not clean_title and not clean_agent_id:
        raise HTTPException(status_code=400, detail="至少需要提供非空的 title 或 agent_id")
    if clean_agent_id:
        agent = await c.sqlite.get_agent(clean_agent_id)
        if agent is None:
            raise HTTPException(status_code=404, detail=f"Agent {clean_agent_id} not found")
    updated = await c.sqlite.update_chat_session(
        session_id,
        title=clean_title or None,
        agent_id=clean_agent_id or None,
    )
    if updated is None:
        raise HTTPException(status_code=404, detail=f"Session {session_id} not found")
    return updated


@router.delete("/api/chat/sessions/{session_id}")
async def delete_session(session_id: str, c: AppContainer = Depends(get_container)) -> dict[str, Any]:
    deleted = await c.sqlite.delete_chat_session(session_id)
    return {"deleted": deleted}


@router.post("/api/chat/sessions/{session_id}/messages")
async def send_chat_message(
    session_id: str,
    body: SendMessageRequest,
    c: AppContainer = Depends(get_container),
) -> dict[str, Any]:
    if not body.content.strip():
        raise HTTPException(status_code=400, detail="Message content cannot be empty")
    try:
        return await c.chat_service.send_message(
            session_id=session_id,
            content=body.content,
            page_title=body.page_title,
            active_stock_code=body.active_stock_code,
            active_stock_name=body.active_stock_name,
            agent_id_override=body.agent_id,
            run_id=body.run_id,
        )
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except LlmUnavailableError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/api/chat/sessions/{session_id}/compact")
async def compact_session(session_id: str, c: AppContainer = Depends(get_container)) -> dict[str, Any]:
    res = await c.context_manager.maybe_compact(session_id, llm_gateway=c.llm_gateway, force=True)
    detail = await c.chat_service.get_session_detail(session_id)
    return {**res, "diagnostics": detail["diagnostics"] if detail else {}}


@router.post("/api/chat/sessions/{session_id}/cancel")
async def cancel_session_run(session_id: str, c: AppContainer = Depends(get_container)) -> dict[str, Any]:
    cnt = c.agent_runner.cancel_run(session_id=session_id)
    cnt += c.panel_service.cancel_run(session_id=session_id)
    return {"cancelled": cnt}


@router.post("/api/ai/market-analysis")
async def ai_market_analysis(
    body: MarketAnalysisRequest,
    c: AppContainer = Depends(get_container),
) -> dict[str, Any]:
    try:
        res = await c.chat_service.run_market_analysis(
            focus=body.focus,
            agent_id=body.agent_id,
            run_id=body.run_id,
        )
        return {
            "run_id": res.run_id,
            "agent_id": res.agent_id,
            "status": res.status,
            "output": res.output,
            "tool_trace": res.tool_trace,
            "usage": res.usage,
            "truncated": res.truncated,
            "error": res.error,
        }
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except LlmUnavailableError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/api/ai/stock-report/{ts_code}")
async def ai_stock_report(
    ts_code: str,
    body: StockReportRequest,
    c: AppContainer = Depends(get_container),
) -> dict[str, Any]:
    try:
        res = await c.chat_service.run_stock_report(
            ts_code,
            mode=body.mode,
            agent_id=body.agent_id,
            run_id=body.run_id,
        )
        return {
            "run_id": res.run_id,
            "agent_id": res.agent_id,
            "status": res.status,
            "output": res.output,
            "tool_trace": res.tool_trace,
            "usage": res.usage,
            "truncated": res.truncated,
            "error": res.error,
        }
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except LlmUnavailableError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/api/ai/panel-analysis")
async def ai_panel_analysis(
    body: PanelAnalysisRequest,
    c: AppContainer = Depends(get_container),
) -> dict[str, Any]:
    try:
        return await c.panel_service.run_panel(
            target_type=body.target_type,
            ts_code=body.ts_code,
            question=body.question,
            style_agent_ids=body.style_agent_ids,
            include_verdict=body.include_verdict,
            session_id=body.session_id,
            run_id=body.run_id,
        )
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except LlmUnavailableError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/api/ai/anomaly-attribution/{event_id}")
async def ai_anomaly_attribution(
    event_id: str,
    c: AppContainer = Depends(get_container),
) -> dict[str, Any]:
    try:
        return await c.chat_service.run_anomaly_attribution(event_id)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except LlmUnavailableError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

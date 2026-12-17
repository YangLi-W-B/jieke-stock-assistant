from __future__ import annotations

from datetime import date, datetime, timedelta
from typing import Any, Optional

from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import PlainTextResponse

from app.api.deps import AppContainer, get_container, verify_access_token
from app.core.calendar import SHANGHAI_TZ
from app.core.rules import normalize_ts_code
from app.timemachine.coach_service import CoachUnconfiguredError
from app.timemachine.drill_service import DrillDataError, DrillNotFoundError
from app.timemachine.models import (
    AnalogSearchRequest,
    AnalogSearchResponse,
    CoachExplainAnalogRequest,
    CoachExplainDrillRequest,
    CoachExplainResponse,
    DrillRevealRequest,
    DrillStartRequest,
    DrillViewResponse,
    ReviewNoteCreateRequest,
    ReviewNoteRecord,
    ReviewNoteUpdateRequest,
    ScopeCatalogResponse,
    TimeMachineStatsResponse,
)

router = APIRouter(
    prefix="/api/timemachine",
    tags=["timemachine"],
    dependencies=[Depends(verify_access_token)],
)


@router.post("/analog/search", response_model=AnalogSearchResponse)
async def analog_search(
    req: AnalogSearchRequest,
    c: AppContainer = Depends(get_container),
) -> AnalogSearchResponse:
    try:
        canon = normalize_ts_code(req.ts_code)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=f"无效股票代码：{exc}") from exc

    end_dt: date
    if req.end_date:
        try:
            end_dt = date.fromisoformat(req.end_date[:10])
        except ValueError as exc:
            raise HTTPException(status_code=422, detail="无效的 end_date 格式，请使用 YYYY-MM-DD") from exc
    else:
        end_dt = c.calendar.completed_session_day(datetime.now(SHANGHAI_TZ))

    # Ensure target stock has enough local daily bars (on-demand cold-start fetch via free DataRouter)
    await c.drill_service.ensure_stock_bars(
        canon,
        start_date=end_dt - timedelta(days=540),
        end_date=end_dt,
        min_bars=max(60, int(req.window_size)),
    )

    peer_res = await c.peer_resolver.resolve(
        canon,
        req.scope,
        sector_name=req.sector_name,
        watchlist_group=req.watchlist_group,
    )
    try:
        return await c.analog_engine.search(
            req.model_copy(update={"ts_code": canon}),
            candidate_codes=peer_res.candidate_codes,
            cutoff_date=end_dt if req.end_date else None,
            effective_scope=peer_res.effective_scope,
            scope_note=peer_res.scope_note,
            resolved_concepts=peer_res.resolved_concepts,
            peer_total=peer_res.peer_total,
            peer_with_bars=peer_res.peer_with_bars,
        )
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@router.get("/analog/scopes", response_model=ScopeCatalogResponse)
async def analog_scopes(c: AppContainer = Depends(get_container)) -> ScopeCatalogResponse:
    return await c.peer_resolver.list_scopes()


@router.post("/analog/explain", response_model=CoachExplainResponse)
async def analog_explain(
    req: CoachExplainAnalogRequest,
    c: AppContainer = Depends(get_container),
) -> CoachExplainResponse:
    try:
        return await c.coach_service.explain_analog(req)
    except CoachUnconfiguredError as exc:
        raise HTTPException(
            status_code=400,
            detail={"code": exc.code, "message": exc.message},
        ) from exc


@router.get("/drills/scenarios")
async def list_drill_scenarios(c: AppContainer = Depends(get_container)) -> dict[str, Any]:
    items = await c.drill_service.list_scenarios()
    return {"items": [item.model_dump(mode="json") for item in items]}


@router.post("/drills/start", response_model=DrillViewResponse)
async def start_drill(
    req: DrillStartRequest,
    c: AppContainer = Depends(get_container),
) -> DrillViewResponse:
    try:
        return await c.drill_service.start_drill(req)
    except DrillDataError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@router.post("/drills/{drill_id}/reveal", response_model=DrillViewResponse)
async def reveal_drill(
    drill_id: str,
    req: DrillRevealRequest,
    c: AppContainer = Depends(get_container),
) -> DrillViewResponse:
    try:
        return await c.drill_service.reveal_drill(drill_id, req)
    except DrillNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except DrillDataError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@router.post("/drills/{drill_id}/explain", response_model=CoachExplainResponse)
async def explain_drill(
    drill_id: str,
    req: CoachExplainDrillRequest,
    c: AppContainer = Depends(get_container),
) -> CoachExplainResponse:
    try:
        return await c.coach_service.explain_drill(drill_id, req)
    except CoachUnconfiguredError as exc:
        raise HTTPException(
            status_code=400,
            detail={"code": exc.code, "message": exc.message},
        ) from exc
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@router.get("/notes")
async def list_notes(
    note_type: str = Query(default=""),
    tag: str = Query(default=""),
    result: str = Query(default=""),
    search: str = Query(default=""),
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    c: AppContainer = Depends(get_container),
) -> dict[str, Any]:
    total, items = await c.timemachine_store.list_notes(
        note_type=note_type,
        tag=tag,
        result=result,
        search=search,
        limit=limit,
        offset=offset,
    )
    return {"total": total, "items": [n.model_dump(mode="json") for n in items]}


@router.post("/notes", response_model=ReviewNoteRecord)
async def create_note(
    req: ReviewNoteCreateRequest,
    c: AppContainer = Depends(get_container),
) -> ReviewNoteRecord:
    if not req.title.strip():
        raise HTTPException(status_code=422, detail="笔记标题不能为空")
    return await c.timemachine_store.create_note(req)


@router.get("/notes/export")
async def export_notes(
    note_id: Optional[str] = Query(default=None),
    note_type: str = Query(default=""),
    tag: str = Query(default=""),
    result: str = Query(default=""),
    search: str = Query(default=""),
    c: AppContainer = Depends(get_container),
) -> PlainTextResponse:
    if note_id:
        note = await c.timemachine_store.get_note(note_id)
        if note is None:
            raise HTTPException(status_code=404, detail=f"未找到复盘笔记：{note_id}")
        notes = [note]
    else:
        _, notes = await c.timemachine_store.list_notes(
            note_type=note_type,
            tag=tag,
            result=result,
            search=search,
            limit=500,
            offset=0,
        )
    markdown = c.timemachine_store.render_notes_markdown(notes)
    return PlainTextResponse(
        content=markdown,
        media_type="text/markdown; charset=utf-8",
        headers={"Content-Disposition": 'attachment; filename="alpha-a-review-notes.md"'},
    )


@router.put("/notes/{note_id}", response_model=ReviewNoteRecord)
async def update_note(
    note_id: str,
    req: ReviewNoteUpdateRequest,
    c: AppContainer = Depends(get_container),
) -> ReviewNoteRecord:
    updated = await c.timemachine_store.update_note(note_id, req)
    if updated is None:
        raise HTTPException(status_code=404, detail=f"未找到复盘笔记：{note_id}")
    return updated


@router.delete("/notes/{note_id}")
async def delete_note(
    note_id: str,
    c: AppContainer = Depends(get_container),
) -> dict[str, Any]:
    ok = await c.timemachine_store.delete_note(note_id)
    if not ok:
        raise HTTPException(status_code=404, detail=f"未找到复盘笔记：{note_id}")
    return {"deleted": True, "note_id": note_id}


@router.get("/stats", response_model=TimeMachineStatsResponse)
async def get_stats(
    blind_only: bool = Query(default=True),
    c: AppContainer = Depends(get_container),
) -> TimeMachineStatsResponse:
    return await c.timemachine_store.get_stats(blind_only=blind_only)

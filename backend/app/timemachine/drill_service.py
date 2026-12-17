from __future__ import annotations

import logging
import random
from datetime import date, timedelta
from typing import Any, Optional

from app.core.calendar import TradingCalendar
from app.core.rules import infer_board, normalize_ts_code, split_ts_code
from app.domain.models import Capability, DailyBar, Stock
from app.providers.router import DataRouter, ProviderUnavailableError
from app.storage.duckdb_store import DuckDBWarehouse
from app.storage.sqlite import SQLiteStore
from app.timemachine.analog_engine import AnalogEngine
from app.timemachine.classic_scenarios import (
    CLASSIC_SCENARIOS,
    ClassicScenarioSpec,
    get_scenario,
    list_public_scenarios,
)
from app.timemachine.context_builder import HistoricalContextBuilder, mask_context_for_blind
from app.timemachine.feature_cache import KlineFeatureCache
from app.timemachine.models import (
    AnalogSearchRequest,
    ClassicScenarioPublic,
    DrillBarPoint,
    DrillContextPack,
    DrillRevealRequest,
    DrillStartRequest,
    DrillViewResponse,
    PredictionDirection,
    ReviewNoteCreateRequest,
    grade_prediction,
)
from app.timemachine.store import TimeMachineStore

logger = logging.getLogger(__name__)

_HISTORY_BARS_DISPLAY = 60
_FUTURE_BARS_MAX = 20


class DrillNotFoundError(LookupError):
    """Raised when a drill_id does not exist."""


class DrillDataError(ValueError):
    """Raised when insufficient local/upstream bar data exists to run or reveal a drill."""


def _parse_iso_date(raw: Optional[str]) -> Optional[date]:
    text = str(raw or "").strip()
    if not text:
        return None
    try:
        return date.fromisoformat(text[:10])
    except ValueError:
        return None


def _bar_to_dict(bar: DailyBar) -> dict[str, Any]:
    return {
        "trade_date": bar.trade_date.isoformat(),
        "open": round(float(bar.open), 2),
        "high": round(float(bar.high), 2),
        "low": round(float(bar.low), 2),
        "close": round(float(bar.close), 2),
        "volume": round(float(bar.volume), 2),
        "change_pct": round(float(bar.change_pct), 2),
    }


def _format_drill_bars(
    bars: list[dict[str, Any]],
    *,
    blind_mode: bool,
    t0_close: float,
    is_future: bool = False,
) -> list[DrillBarPoint]:
    scale = (100.0 / t0_close) if (blind_mode and t0_close > 0) else 1.0
    n = len(bars)
    out: list[DrillBarPoint] = []
    for idx, b in enumerate(bars):
        td = str(b.get("trade_date") or "")
        if is_future:
            display_date = f"T+{idx + 1}" if blind_mode else td
        else:
            offset = n - 1 - idx
            rel = "T0" if offset == 0 else f"T-{offset}"
            display_date = rel if blind_mode else td
        out.append(
            DrillBarPoint(
                display_date=display_date,
                trade_date=None if blind_mode else td,
                open=round(float(b["open"]) * scale, 2),
                high=round(float(b["high"]) * scale, 2),
                low=round(float(b["low"]) * scale, 2),
                close=round(float(b["close"]) * scale, 2),
                volume=round(float(b["volume"]), 2),
                change_pct=round(float(b.get("change_pct") or 0.0), 2),
            )
        )
    if blind_mode and not is_future and out:
        # Pin T0 close strictly to 100.00 to avoid floating-point rounding drift
        out[-1].close = 100.0
    return out


def _compute_future_metrics(
    t0_close: float,
    future_bars: list[dict[str, Any]],
    horizon: int,
) -> tuple[dict[str, Optional[float]], float, Optional[float], Optional[float]]:
    actual_returns: dict[str, Optional[float]] = {"5": None, "10": None, "20": None}
    if t0_close <= 0 or not future_bars:
        return actual_returns, 0.0, None, None
    for h in (5, 10, 20):
        if len(future_bars) >= h:
            c_h = float(future_bars[h - 1]["close"])
            actual_returns[str(h)] = round((c_h / t0_close - 1.0) * 100.0, 2)

    eff_n = min(horizon, len(future_bars))
    window_slice = future_bars[:eff_n]
    end_close = float(window_slice[-1]["close"])
    actual_ret = round((end_close / t0_close - 1.0) * 100.0, 2)
    lows = [float(b.get("low") or b["close"]) for b in window_slice]
    highs = [float(b.get("high") or b["close"]) for b in window_slice]
    max_dd = round((min(lows) / t0_close - 1.0) * 100.0, 2)
    max_ru = round((max(highs) / t0_close - 1.0) * 100.0, 2)
    return actual_returns, actual_ret, max_dd, max_ru


def _format_auto_note_markdown(
    *,
    stock_name: str,
    ts_code: str,
    as_of_date: str,
    horizon: int,
    prediction: str,
    actual_direction: str,
    actual_return_pct: float,
    is_correct: bool,
    rationale: str,
    analog_summary: dict[str, Any],
    revealed_scenario: Optional[dict[str, str]] = None,
) -> str:
    dir_map = {"BULLISH": "看涨", "NEUTRAL": "震荡", "BEARISH": "看跌"}
    lines: list[str] = [
        f"- **标的与节点**：{stock_name}（`{ts_code}`） @ `{as_of_date}`",
        f"- **我的判断**：未来 {horizon} 日 **{dir_map.get(prediction, prediction)}**",
        f"- **真实走势**：`{actual_return_pct:+.2f}%`（{dir_map.get(actual_direction, actual_direction)}）→ **{'命中' if is_correct else '失手'}**",
    ]
    if rationale.strip():
        lines.append(f"- **当时判断理由**：{rationale.strip()}")
    if analog_summary.get("available"):
        wr = analog_summary.get("win_rate")
        med = analog_summary.get("median_return")
        cnt = analog_summary.get("sample_count")
        lines.append(
            f"- **T0 历史分身统计**（Top {cnt}）：胜率 `{wr}%`，中位收益 `{med:+.2f}%`"
            if isinstance(med, (int, float))
            else f"- **T0 历史分身统计**（Top {cnt}）：胜率 `{wr}%`"
        )
    if revealed_scenario:
        lines.append(f"- **战役复盘背景**：{revealed_scenario.get('title', '')} — {revealed_scenario.get('body', '')}")
    lines.append("\n### 事后反思\n- ")
    return "\n".join(lines)


class DrillService:
    """Manages leak-free blind K-line drills, classic scenarios, grading, and auto-notes."""

    def __init__(
        self,
        store: TimeMachineStore,
        warehouse: DuckDBWarehouse,
        cache: KlineFeatureCache,
        analog_engine: AnalogEngine,
        context_builder: HistoricalContextBuilder,
        router: DataRouter,
        sqlite: SQLiteStore,
        calendar: TradingCalendar,
    ) -> None:
        self.store = store
        self.warehouse = warehouse
        self.cache = cache
        self.analog_engine = analog_engine
        self.context_builder = context_builder
        self.router = router
        self.sqlite = sqlite
        self.calendar = calendar

    async def list_scenarios(self) -> list[ClassicScenarioPublic]:
        completed = await self.store.list_completed_scenario_ids()
        return list_public_scenarios(completed)

    async def ensure_stock_bars(
        self,
        ts_code: str,
        *,
        start_date: date,
        end_date: date,
        min_bars: int = 30,
        fallback_name: str = "",
    ) -> tuple[list[DailyBar], str, str]:
        """Return QFQ daily bars for ts_code, auto-fetching via free DataRouter on cold start."""
        canon = normalize_ts_code(ts_code)
        bars = await self.warehouse.query_daily_bars(
            canon, start_date=start_date, end_date=end_date, adjust="qfq", limit=800
        )
        needs_fetch = (
            len(bars) < min_bars
            or (bars and bars[0].trade_date > start_date + timedelta(days=30))
            or (bars and bars[-1].trade_date < end_date - timedelta(days=15))
        )
        if needs_fetch:
            try:
                env = await self.router.fetch(
                    Capability.DAILY_BAR,
                    "fetch_daily_bars",
                    canon,
                    start_date,
                    end_date,
                    accept=bool,
                )
                if env.data:
                    existing_stock = await self.warehouse.get_stock(canon)
                    if existing_stock is None:
                        sym, ex = split_ts_code(canon)
                        await self.warehouse.upsert_stocks(
                            [
                                Stock(
                                    ts_code=canon,
                                    symbol=sym,
                                    name=fallback_name or canon,
                                    exchange=ex,
                                    board=infer_board(canon),
                                )
                            ]
                        )
                    await self.warehouse.upsert_daily_bars(env.data)
                    self.cache.invalidate()
                    bars = await self.warehouse.query_daily_bars(
                        canon, start_date=start_date, end_date=end_date, adjust="qfq", limit=800
                    )
            except (ProviderUnavailableError, Exception) as exc:
                logger.debug("On-demand daily_bars fetch failed for %s: %s", canon, exc)

        stock = await self.warehouse.get_stock(canon)
        name = (stock.name if stock and stock.name else fallback_name) or canon
        industry = stock.industry if stock and stock.industry else ""
        return bars, name, industry

    async def _pick_random_candidate(self, req: DrillStartRequest) -> tuple[str, str, str, date]:
        snapshot = await self.cache.get_snapshot()
        min_history = max(_HISTORY_BARS_DISPLAY, int(req.window_size))
        min_total = min_history + _FUTURE_BARS_MAX

        watchlist_codes: Optional[set[str]] = None
        if req.watchlist_only:
            wl = await self.sqlite.list_watchlist()
            watchlist_codes = {str(item["ts_code"]) for item in wl if item.get("ts_code")}

        industry_filter = req.industry.strip()
        eligible_series = []
        for code, series in snapshot.series.items():
            if len(series.dates) < min_total:
                continue
            if industry_filter and series.industry != industry_filter:
                continue
            if watchlist_codes is not None and code not in watchlist_codes:
                continue
            eligible_series.append(series)

        if not eligible_series:
            raise DrillDataError(
                "本地暂无满足条件的历史日线样本（需至少 80 个交易日），可切换「经典战役」即时体验，或先前往「系统设置 → 历史同步」补齐日线。"
            )

        rng = random.Random()
        high_signal: list[tuple[str, str, str, date]] = []
        normal_pool: list[tuple[str, str, str, date]] = []

        # Sample bounded number of series to keep random selection sub-50ms
        sampled = rng.sample(eligible_series, min(len(eligible_series), 80))
        for series in sampled:
            lo = min_history - 1
            hi = len(series.dates) - _FUTURE_BARS_MAX - 1
            if hi < lo:
                continue
            # Probe up to 6 candidate dates per stock
            step = max(1, (hi - lo) // 6)
            probe_indices = list(range(lo, hi + 1, step))
            if len(probe_indices) > 8:
                probe_indices = rng.sample(probe_indices, 8)
            for idx in probe_indices:
                c_slice = series.close[idx - 19 : idx + 1]
                v_slice = series.volume[idx - 19 : idx + 1]
                chg_slice = series.change_pct[idx - 4 : idx + 1]
                if len(c_slice) < 20 or len(v_slice) < 20:
                    continue
                med_vol = float(sorted(v_slice.tolist())[len(v_slice) // 2])
                recent_vol_max = float(max(v_slice[-5:]))
                vol_spike = med_vol > 0 and (recent_vol_max / med_vol) >= 1.6
                big_move = any(abs(float(x)) >= 5.0 for x in chg_slice)
                breakout = float(c_slice[-1]) >= float(max(c_slice)) * 0.995 or float(c_slice[-1]) <= float(min(c_slice)) * 1.005
                entry = (series.ts_code, series.name, series.industry, series.dates[idx])
                if vol_spike or big_move or breakout:
                    high_signal.append(entry)
                else:
                    normal_pool.append(entry)

        if high_signal and (not normal_pool or rng.random() < 0.7):
            return rng.choice(high_signal)
        if normal_pool:
            return rng.choice(normal_pool)
        if high_signal:
            return rng.choice(high_signal)
        # Fallback deterministic pick
        chosen = rng.choice(eligible_series)
        idx = rng.randint(min_history - 1, len(chosen.dates) - _FUTURE_BARS_MAX - 1)
        return chosen.ts_code, chosen.name, chosen.industry, chosen.dates[idx]

    async def start_drill(self, req: DrillStartRequest) -> DrillViewResponse:
        scenario: Optional[ClassicScenarioSpec] = None
        min_future = 5
        min_history = max(_HISTORY_BARS_DISPLAY, int(req.window_size))

        if req.mode == "classic":
            if req.scenario_id:
                scenario = get_scenario(req.scenario_id)
                if scenario is None:
                    raise DrillDataError(f"未找到经典战役预设：{req.scenario_id}")
            else:
                completed = await self.store.list_completed_scenario_ids()
                scenario = next((s for s in CLASSIC_SCENARIOS if s.scenario_id not in completed), CLASSIC_SCENARIOS[0])
            canon = normalize_ts_code(scenario.ts_code)
            target_as_of = scenario.as_of_date
            start_dt = target_as_of - timedelta(days=180)
            end_dt = target_as_of + timedelta(days=70)
            bars, stock_name, industry = await self.ensure_stock_bars(
                canon,
                start_date=start_dt,
                end_date=end_dt,
                min_bars=min_history + 10,
                fallback_name=scenario.stock_name,
            )
            min_future = 5
        elif req.mode == "custom":
            if not req.ts_code or not req.as_of_date:
                raise DrillDataError("自选历史复盘需要指定股票代码（ts_code）与截止日期（as_of_date）。")
            try:
                canon = normalize_ts_code(req.ts_code)
            except ValueError as exc:
                raise DrillDataError(f"无效股票代码：{exc}") from exc
            parsed_date = _parse_iso_date(req.as_of_date)
            if parsed_date is None:
                raise DrillDataError("无效的截止日期格式，请使用 YYYY-MM-DD。")
            target_as_of = parsed_date
            start_dt = target_as_of - timedelta(days=180)
            end_dt = target_as_of + timedelta(days=70)
            bars, stock_name, industry = await self.ensure_stock_bars(
                canon,
                start_date=start_dt,
                end_date=end_dt,
                min_bars=int(req.window_size) + 5,
            )
            min_history = int(req.window_size)
            min_future = 5
        else:
            canon, stock_name, industry, target_as_of = await self._pick_random_candidate(req)
            bars = await self.warehouse.query_daily_bars(
                canon,
                start_date=target_as_of - timedelta(days=180),
                end_date=target_as_of + timedelta(days=70),
                adjust="qfq",
                limit=600,
            )
            min_future = _FUTURE_BARS_MAX

        if not bars:
            raise DrillDataError(f"无法获取 {canon} 在 {target_as_of.isoformat()} 附近的历史日线数据。")

        # Find index of largest bar.trade_date <= target_as_of
        cutoff_idx = -1
        for i, b in enumerate(bars):
            if b.trade_date <= target_as_of:
                cutoff_idx = i
            else:
                break

        if cutoff_idx < int(req.window_size) - 1:
            raise DrillDataError(
                f"{canon} 在 {target_as_of.isoformat()} 之前的有效日线不足 {req.window_size} 根，无法开题。"
            )
        remaining = len(bars) - 1 - cutoff_idx
        if remaining < min_future:
            raise DrillDataError(
                f"{canon} 在 {target_as_of.isoformat()} 之后的已完成交易日不足 {min_future} 根（当前仅 {remaining} 根），请选择更早的历史日期。"
            )

        hist_start = max(0, cutoff_idx - max(_HISTORY_BARS_DISPLAY, int(req.window_size)) + 1)
        history_bars = bars[hist_start : cutoff_idx + 1]
        future_bars = bars[cutoff_idx + 1 : cutoff_idx + 1 + _FUTURE_BARS_MAX]
        actual_as_of = history_bars[-1].trade_date
        t0_close = float(history_bars[-1].close)
        bar_dates = [b.trade_date for b in history_bars]

        scenario_id = scenario.scenario_id if scenario else None
        is_repeat = await self.store.has_revealed_drill_for(
            scenario_id, canon, actual_as_of.isoformat()
        )
        counts_for_stats = bool(
            req.blind_mode and req.mode in ("random", "classic") and not is_repeat
        )

        raw_context = await self.context_builder.build(
            canon,
            stock_name,
            actual_as_of,
            bar_dates,
            scenario=scenario,
        )

        hist_dicts = [_bar_to_dict(b) for b in history_bars]
        fut_dicts = [_bar_to_dict(b) for b in future_bars]
        stored_context = raw_context.model_dump(mode="json")
        stored_context["_history_bars"] = hist_dicts
        stored_context["_industry"] = industry

        created = await self.store.create_drill(
            ts_code=canon,
            stock_name=stock_name,
            as_of_date=actual_as_of.isoformat(),
            window_size=int(req.window_size),
            blind_mode=bool(req.blind_mode),
            source_type=req.mode,
            scenario_id=scenario_id,
            is_repeat=is_repeat,
            counts_for_stats=counts_for_stats,
            context_pack=stored_context,
            future_bars=fut_dicts,
        )
        drill_id = str(created["drill_id"])

        if req.blind_mode:
            display_context = mask_context_for_blind(
                raw_context,
                stock_name=stock_name,
                ts_code=canon,
                bar_dates=bar_dates,
                scenario=scenario,
            )
            display_name = f"盲测标的 #{drill_id[-4:].upper()}"
            resp_ts_code = None
            resp_stock_name = None
            resp_industry = ""
            resp_as_of = None
            price_scaled = True
        else:
            display_context = raw_context
            display_name = f"{stock_name} ({canon})"
            resp_ts_code = canon
            resp_stock_name = stock_name
            resp_industry = industry
            resp_as_of = actual_as_of.isoformat()
            price_scaled = False

        return DrillViewResponse(
            drill_id=drill_id,
            status="pending",
            mode=req.mode,
            blind_mode=bool(req.blind_mode),
            counts_for_stats=counts_for_stats,
            is_repeat=is_repeat,
            display_name=display_name,
            ts_code=resp_ts_code,
            stock_name=resp_stock_name,
            industry=resp_industry,
            as_of_date=resp_as_of,
            window_size=int(req.window_size),
            price_scaled=price_scaled,
            bars=_format_drill_bars(hist_dicts, blind_mode=bool(req.blind_mode), t0_close=t0_close),
            context=display_context,
            future_bars=None,
            prediction=None,
            horizon=None,
            rationale="",
            setup_tags=[],
            actual_returns=None,
            actual_return_pct=None,
            actual_direction=None,
            is_correct=None,
            max_drawdown_pct=None,
            max_runup_pct=None,
            analog_summary=None,
            revealed_scenario=None,
            note_id=None,
            ai_critique="",
        )

    async def reveal_drill(self, drill_id: str, req: DrillRevealRequest) -> DrillViewResponse:
        drill = await self.store.get_drill(drill_id)
        if drill is None:
            raise DrillNotFoundError(f"未找到盲测记录：{drill_id}")

        canon = str(drill["ts_code"])
        stock_name = str(drill["stock_name"] or canon)
        as_of_str = str(drill["as_of_date"])
        as_of_dt = date.fromisoformat(as_of_str)
        window_size = int(drill["window_size"] or 20)
        scenario = get_scenario(drill["scenario_id"]) if drill.get("scenario_id") else None

        raw_ctx_dict = dict(drill.get("context_pack") or {})
        hist_dicts: list[dict[str, Any]] = list(raw_ctx_dict.pop("_history_bars", []) or [])
        industry = str(raw_ctx_dict.pop("_industry", "") or "")
        if not hist_dicts:
            qbars = await self.warehouse.query_daily_bars(
                canon, end_date=as_of_dt, adjust="qfq", limit=max(_HISTORY_BARS_DISPLAY, window_size)
            )
            hist_dicts = [_bar_to_dict(b) for b in qbars]
        if not industry:
            st = await self.warehouse.get_stock(canon)
            industry = st.industry if st else ""

        future_dicts: list[dict[str, Any]] = list(drill.get("future_bars") or [])
        if not hist_dicts or not future_dicts:
            raise DrillDataError("该盲测题缺少历史或未来日线快照，无法揭晓。")

        t0_close = float(hist_dicts[-1]["close"])
        raw_context = DrillContextPack.model_validate(raw_ctx_dict)
        revealed_scenario = (
            {"title": scenario.revealed_title, "body": scenario.revealed_background}
            if scenario is not None
            else None
        )

        # Idempotent fast path: if already revealed, return persisted verdict without duplicating notes/stats
        if drill["status"] == "revealed":
            eff_horizon = int(drill.get("horizon") or req.horizon)
            actual_returns, actual_ret, max_dd, max_ru = _compute_future_metrics(
                t0_close, future_dicts, eff_horizon
            )
            saved_pred: PredictionDirection = drill["prediction"] or req.prediction
            _, actual_dir = grade_prediction(
                float(drill["actual_return_pct"]) if drill["actual_return_pct"] is not None else actual_ret,
                eff_horizon,
                saved_pred,
            )
            existing_note = await self.store.get_note_by_drill(drill_id)
            return DrillViewResponse(
                drill_id=drill_id,
                status="revealed",
                mode=drill["source_type"],
                blind_mode=bool(drill["blind_mode"]),
                counts_for_stats=bool(drill["counts_for_stats"]),
                is_repeat=bool(drill["is_repeat"]),
                display_name=f"{stock_name} ({canon})",
                ts_code=canon,
                stock_name=stock_name,
                industry=industry,
                as_of_date=as_of_str,
                window_size=window_size,
                price_scaled=False,
                bars=_format_drill_bars(hist_dicts, blind_mode=False, t0_close=t0_close),
                context=raw_context,
                future_bars=_format_drill_bars(future_dicts, blind_mode=False, t0_close=t0_close, is_future=True),
                prediction=saved_pred,
                horizon=eff_horizon,
                rationale=str(drill.get("rationale") or ""),
                setup_tags=list(drill.get("setup_tags") or []),
                actual_returns=actual_returns,
                actual_return_pct=float(drill["actual_return_pct"]) if drill["actual_return_pct"] is not None else actual_ret,
                actual_direction=actual_dir,
                is_correct=bool(drill["is_correct"]),
                max_drawdown_pct=max_dd,
                max_runup_pct=max_ru,
                analog_summary=drill.get("analog_summary") or {},
                revealed_scenario=revealed_scenario,
                note_id=existing_note.note_id if existing_note else None,
                ai_critique=str(drill.get("ai_critique") or ""),
            )

        # Fresh reveal: compute metrics, grade, run strictly zero-lookahead analog search
        eff_horizon = int(req.horizon)
        if len(future_dicts) < eff_horizon:
            for fallback_h in (10, 5):
                if len(future_dicts) >= fallback_h:
                    eff_horizon = fallback_h
                    break
        actual_returns, actual_ret, max_dd, max_ru = _compute_future_metrics(
            t0_close, future_dicts, eff_horizon
        )
        is_correct, actual_dir = grade_prediction(actual_ret, eff_horizon, req.prediction)

        analog_summary: dict[str, Any] = {"available": False, "note": "本地历史对比样本不足"}
        try:
            analog_req = AnalogSearchRequest(
                ts_code=canon,
                end_date=as_of_str,
                window_size=window_size if window_size in (15, 20, 30, 45) else 20,  # type: ignore[arg-type]
                scope="all",
                horizon=eff_horizon if eff_horizon in (5, 10, 20) else 10,  # type: ignore[arg-type]
                top_k=10,
            )
            analog_resp = await self.analog_engine.search(
                analog_req,
                cutoff_date=as_of_dt,
                effective_scope="all",
            )
            h_stat = analog_resp.horizon_stats.get(str(eff_horizon))
            if h_stat and h_stat.sample_count > 0:
                _, analog_dir = grade_prediction(h_stat.median_return, eff_horizon, req.prediction)
                analog_summary = {
                    "available": True,
                    "horizon": eff_horizon,
                    "sample_count": h_stat.sample_count,
                    "win_rate": h_stat.win_rate,
                    "median_return": h_stat.median_return,
                    "mean_return": h_stat.mean_return,
                    "median_max_drawdown": h_stat.median_max_drawdown,
                    "profit_loss_ratio": h_stat.profit_loss_ratio,
                    "consensus_direction": analog_dir,
                    "fan": analog_resp.fan.model_dump(mode="json"),
                    "cases": [c.model_dump(mode="json") for c in analog_resp.cases[:5]],
                    "scanned_stocks": analog_resp.scanned_stocks,
                    "scanned_windows": analog_resp.scanned_windows,
                }
        except Exception as exc:
            logger.debug("Zero-lookahead analog summary skipped for %s @ %s: %s", canon, as_of_str, exc)

        await self.store.mark_drill_revealed(
            drill_id,
            prediction=req.prediction,
            horizon=eff_horizon,
            rationale=req.rationale,
            setup_tags=req.setup_tags,
            actual_return_pct=actual_ret,
            is_correct=is_correct,
            analog_summary=analog_summary,
        )

        # Auto-create linked review note (idempotent by drill_id)
        note_title = f"盲测复盘 · {stock_name} ({as_of_str}) · {'命中' if is_correct else '失手'}"
        note_content = _format_auto_note_markdown(
            stock_name=stock_name,
            ts_code=canon,
            as_of_date=as_of_str,
            horizon=eff_horizon,
            prediction=req.prediction,
            actual_direction=actual_dir,
            actual_return_pct=actual_ret,
            is_correct=is_correct,
            rationale=req.rationale,
            analog_summary=analog_summary,
            revealed_scenario=revealed_scenario,
        )
        note_snapshot = {
            "rationale": req.rationale.strip(),
            "context": raw_context.model_dump(mode="json"),
            "analog_summary": analog_summary,
            "actual_returns": actual_returns,
            "max_drawdown_pct": max_dd,
            "max_runup_pct": max_ru,
        }
        note = await self.store.create_note(
            ReviewNoteCreateRequest(
                note_type="drill",
                ts_code=canon,
                stock_name=stock_name,
                trade_date=as_of_str,
                title=note_title,
                content_md=note_content,
                tags=req.setup_tags,
                verdict=req.prediction,
                horizon=eff_horizon,
                outcome_pct=actual_ret,
                is_correct=is_correct,
                snapshot=note_snapshot,
            ),
            drill_id=drill_id,
        )

        return DrillViewResponse(
            drill_id=drill_id,
            status="revealed",
            mode=drill["source_type"],
            blind_mode=bool(drill["blind_mode"]),
            counts_for_stats=bool(drill["counts_for_stats"]),
            is_repeat=bool(drill["is_repeat"]),
            display_name=f"{stock_name} ({canon})",
            ts_code=canon,
            stock_name=stock_name,
            industry=industry,
            as_of_date=as_of_str,
            window_size=window_size,
            price_scaled=False,
            bars=_format_drill_bars(hist_dicts, blind_mode=False, t0_close=t0_close),
            context=raw_context,
            future_bars=_format_drill_bars(future_dicts, blind_mode=False, t0_close=t0_close, is_future=True),
            prediction=req.prediction,
            horizon=eff_horizon,
            rationale=req.rationale,
            setup_tags=req.setup_tags,
            actual_returns=actual_returns,
            actual_return_pct=actual_ret,
            actual_direction=actual_dir,
            is_correct=is_correct,
            max_drawdown_pct=max_dd,
            max_runup_pct=max_ru,
            analog_summary=analog_summary,
            revealed_scenario=revealed_scenario,
            note_id=note.note_id,
            ai_critique="",
        )

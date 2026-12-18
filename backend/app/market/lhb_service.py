from __future__ import annotations

import asyncio
import time
from collections import defaultdict
from datetime import date, datetime, timedelta
from typing import Any, Callable, Optional

from app.core.calendar import SHANGHAI_TZ, TradingCalendar
from app.core.rules import normalize_ts_code
from app.domain.models import Capability, DataEnvelope, DragonTigerRecord
from app.market.aggregator import _is_post_close_final
from app.providers.router import DataRouter, ProviderUnavailableError
from app.storage.duckdb_store import DuckDBWarehouse
from app.storage.sqlite import SQLiteStore

# Built-in A-share famous institutional & hot-money seat patterns (substring match)
BUILTIN_SEAT_TAGS: list[tuple[str, str]] = [
    ("机构专用", "机构"),
    ("沪股通专用", "北向"),
    ("深股通专用", "北向"),
    ("拉萨", "拉萨散户"),
    ("上海江苏路", "章盟主"),
    ("宁波桑田路", "桑田路"),
    ("西安朱雀大街", "方新侠"),
    ("南京太平南路", "作手新一"),
    ("北京广渠门内大街", "呼家楼"),
    ("大连黄河路", "陈小群"),
    ("北京中关村大街", "消闲派"),
    ("上海宛平南路", "炒股养家"),
    ("中金上海分公司", "量化打板"),
    ("上海分公司", "量化/游资"),
]


class LhbService:
    """Dragon-Tiger List enrichment, seat tagging, reverse-lookup, and real post-event return stats."""

    def __init__(
        self,
        router: DataRouter,
        warehouse: DuckDBWarehouse,
        sqlite: SQLiteStore,
        calendar: TradingCalendar | None = None,
        now_fn: Callable[[], datetime] | None = None,
    ) -> None:
        self.router = router
        self.warehouse = warehouse
        self.sqlite = sqlite
        self.calendar = calendar or TradingCalendar()
        self._now_fn = now_fn
        self._seat_backfill_last: dict[date, float] = {}

    def _now(self) -> datetime:
        dt = self._now_fn() if self._now_fn is not None else datetime.now(SHANGHAI_TZ)
        return dt.astimezone(SHANGHAI_TZ) if dt.tzinfo else dt.replace(tzinfo=SHANGHAI_TZ)

    async def _all_tag_rules(self) -> list[tuple[str, str]]:
        custom = await self.sqlite.list_seat_tags()
        # User custom tags take precedence over built-in rules
        return [(c["pattern"], c["tag_label"]) for c in custom] + BUILTIN_SEAT_TAGS

    @staticmethod
    def _match_tag(seat_name: str, rules: list[tuple[str, str]]) -> Optional[str]:
        for pattern, label in rules:
            if pattern and pattern in seat_name:
                return label
        return None

    async def _enrich_records(self, records: list[DragonTigerRecord]) -> list[DragonTigerRecord]:
        rules = await self._all_tag_rules()
        enriched: list[DragonTigerRecord] = []
        for rec in records:
            inst_net = 0.0
            has_inst = False
            new_seats = []
            for seat in rec.seats:
                tag = seat.seat_tag or self._match_tag(seat.seat_name, rules)
                if tag == "机构" or "机构专用" in seat.seat_name:
                    has_inst = True
                    inst_net += seat.net_amount
                new_seats.append(seat.model_copy(update={"seat_tag": tag}))
            enriched.append(
                rec.model_copy(
                    update={
                        "seats": new_seats,
                        "inst_net_buy": round(inst_net, 2) if has_inst else rec.inst_net_buy,
                    }
                )
            )
        return enriched

    async def get_daily(
        self,
        trade_date: Optional[date] = None,
        *,
        prefer_archive: bool = False,
        force_refresh: bool = False,
    ) -> DataEnvelope[list[DragonTigerRecord]]:
        now = self._now()
        target_date = trade_date or self.calendar.completed_session_day(now)
        if prefer_archive and not force_refresh:
            finalized = target_date < now.date() or await self.sqlite.is_archive_finalized("lhb", target_date)
            if finalized:
                archived = await self.warehouse.query_dragon_tiger_by_date(target_date)
                if archived and all(row.net_buy is not None for row in archived):
                    return DataEnvelope(
                        data=await self._enrich_records(archived),
                        provider_id="archive:duckdb",
                        fetched_at=now,
                        is_degraded=False,
                    )

        is_degraded = False
        reason: Optional[str] = None
        provider_id = "duckdb"
        partial_rows: list[DragonTigerRecord] = []
        partial_provider = "unknown"

        def record_partial(pid: str, rows: list[DragonTigerRecord]) -> None:
            nonlocal partial_rows, partial_provider
            targeted = [row for row in rows if row.trade_date == target_date]
            if len(targeted) > len(partial_rows):
                partial_rows = targeted
                partial_provider = pid

        def has_amounts(rows: list[DragonTigerRecord]) -> bool:
            targeted = [row for row in rows if row.trade_date == target_date]
            return any(row.net_buy is not None for row in targeted)

        phase = "final" if _is_post_close_final(now, target_date, (17, 35)) else "intraday"
        try:
            env = await asyncio.wait_for(self.router.fetch(
                Capability.DRAGON_TIGER,
                "fetch_dragon_tiger",
                target_date,
                cache_key=f"lhb:{target_date.isoformat()}:{phase}",
                ttl_seconds=120.0,
                per_attempt_timeout=5.0,
                force_refresh=force_refresh,
                accept=has_amounts,
                on_rejected=record_partial,
            ), timeout=5.5)
            rows = [row for row in env.data if row.trade_date == target_date]
            if rows:
                await self.warehouse.upsert_dragon_tiger(await self._enrich_records(rows))
                enriched = await self._enrich_records(await self.warehouse.query_dragon_tiger_by_date(target_date))
                partial = any(row.net_buy is None for row in enriched)
                if (
                    not partial
                    and not env.provider_id.startswith("cache:")
                    and _is_post_close_final(now, target_date, (17, 35))
                ):
                    await self.sqlite.mark_archive_finalized("lhb", target_date, env.provider_id)
                return DataEnvelope(
                    data=enriched,
                    provider_id=env.provider_id,
                    fetched_at=env.fetched_at,
                    upstream_id=env.upstream_id,
                    is_degraded=env.is_degraded or partial,
                    degraded_reason=env.degraded_reason or ("lhb_totals_incomplete" if partial else None),
                )
            is_degraded = True
            reason = "empty_live_lhb_response"
        except (ProviderUnavailableError, asyncio.TimeoutError) as exc:
            is_degraded = True
            reason = f"cached_lhb_fallback ({exc})"

        cached = await self.warehouse.query_dragon_tiger_by_date(target_date)
        if not cached and partial_rows:
            await self.warehouse.upsert_dragon_tiger(partial_rows)
            return DataEnvelope(
                data=await self._enrich_records(partial_rows),
                provider_id=partial_provider, fetched_at=now, is_degraded=True,
                degraded_reason="lhb_partial_source_no_amounts",
            )
        if not cached and trade_date is None:
            cached = await self.warehouse.query_dragon_tiger_by_date(None)
        if cached:
            cached = await self._enrich_records(cached)
        return DataEnvelope(
            data=cached,
            provider_id=f"cache:{provider_id}",
            fetched_at=now,
            is_degraded=is_degraded,
            degraded_reason=reason,
        )

    async def _attach_returns(self, rec: DragonTigerRecord) -> dict[str, Any]:
        future_closes = await self.warehouse.query_future_closes(rec.ts_code, rec.trade_date, limit=5)
        base = rec.close if rec.close > 0 else None

        def _ret(idx: int) -> Optional[float]:
            if base is None or len(future_closes) <= idx:
                return None
            return round((future_closes[idx] - base) / base * 100.0, 2)

        return {
            **rec.model_dump(mode="json"),
            "next_1d_pct": _ret(0),
            "next_3d_pct": _ret(2),
            "next_5d_pct": _ret(4),
        }

    async def get_stock_history(self, ts_code: str, *, days: int = 90) -> list[dict[str, Any]]:
        canon = normalize_ts_code(ts_code)
        since = datetime.now(SHANGHAI_TZ).date() - timedelta(days=days)
        records = await self.warehouse.query_stock_dragon_tiger(canon, since_date=since, limit=30)
        if not records:
            # Cold local cache: try loading the latest daily LHB once so stock drawer isn't empty
            try:
                await self.get_daily(prefer_archive=True)
                records = await self.warehouse.query_stock_dragon_tiger(canon, since_date=since, limit=30)
            except Exception:
                pass
        if records and not records[0].seats:
            records[0] = await self._refresh_seats(records[0])
        enriched = await self._enrich_records(records)
        return [await self._attach_returns(r) for r in enriched]

    async def refresh_record_seats(self, ts_code: str, trade_date: date) -> Optional[DragonTigerRecord]:
        """On-demand seat loader when a user expands a row whose seats were not yet fetched."""
        canon = normalize_ts_code(ts_code)
        day_rows = await self.warehouse.query_dragon_tiger_by_date(trade_date)
        target = next((r for r in day_rows if r.ts_code == canon), None)
        if target is None:
            return None
        if target.seats:
            return (await self._enrich_records([target]))[0]
        return await self._refresh_seats(target)

    async def _refresh_seats(self, record: DragonTigerRecord) -> DragonTigerRecord:
        try:
            env = await asyncio.wait_for(self.router.fetch(
                Capability.DRAGON_TIGER_SEATS, "fetch_dragon_tiger_seats", record.ts_code, record.trade_date,
                cache_key=f"lhb:seats:{record.ts_code}:{record.trade_date}", accept=bool,
            ), timeout=6)
        except (ProviderUnavailableError, asyncio.TimeoutError):
            return record
        if not env.data:
            return record
        [record] = await self._enrich_records([record.model_copy(update={"seats": env.data})])
        await self.warehouse.upsert_dragon_tiger([record])
        return record

    async def backfill_top_seats(self, records: list[DragonTigerRecord], limit: int = 3) -> int:
        added = 0
        candidates = sorted(
            (row for row in records if not row.seats and row.net_buy is not None),
            key=lambda row: abs(row.net_buy or 0), reverse=True,
        )
        for row in candidates[:limit]:
            added += len((await self._refresh_seats(row)).seats)
        return added

    async def backfill_top_seats_if_needed(
        self,
        records: list[DragonTigerRecord],
        limit: int = 10,
        *,
        cooldown_seconds: float = 900.0,
    ) -> int:
        if not records or any(r.seats for r in records):
            return 0
        target_day = records[0].trade_date
        now_mono = time.monotonic()
        last = self._seat_backfill_last.get(target_day)
        if last is not None and (now_mono - last) < cooldown_seconds:
            return 0
        self._seat_backfill_last[target_day] = now_mono
        try:
            return await self.backfill_top_seats(records, limit=limit)
        except Exception:
            return 0

    async def get_seat_activity(self, seat_query: str, *, days: int = 30) -> dict[str, Any]:
        q = seat_query.strip()
        since = datetime.now(SHANGHAI_TZ).date() - timedelta(days=days)
        records = await self.warehouse.query_recent_dragon_tiger(since_date=since, limit=600)
        enriched = await self._enrich_records(records)
        rules = await self._all_tag_rules()

        trades: list[dict[str, Any]] = []
        r1_list: list[float] = []
        r3_list: list[float] = []
        total_net = 0.0
        matched_tag = self._match_tag(q, rules)

        for rec in enriched:
            matched_seats = [
                s for s in rec.seats if q in s.seat_name or (s.seat_tag and q == s.seat_tag)
            ]
            if not matched_seats:
                continue
            with_ret = await self._attach_returns(rec)
            seat_net = sum(s.net_amount for s in matched_seats)
            total_net += seat_net
            if matched_tag is None:
                matched_tag = matched_seats[0].seat_tag
            if with_ret["next_1d_pct"] is not None:
                r1_list.append(with_ret["next_1d_pct"])
            if with_ret["next_3d_pct"] is not None:
                r3_list.append(with_ret["next_3d_pct"])
            trades.append(
                {
                    "ts_code": rec.ts_code,
                    "name": rec.name,
                    "trade_date": rec.trade_date.isoformat(),
                    "change_pct": rec.change_pct,
                    "seat_name": matched_seats[0].seat_name,
                    "direction": matched_seats[0].direction,
                    "seat_net_amount": round(seat_net, 2),
                    "next_1d_pct": with_ret["next_1d_pct"],
                    "next_3d_pct": with_ret["next_3d_pct"],
                    "next_5d_pct": with_ret["next_5d_pct"],
                }
            )

        win_1d = round(sum(1 for x in r1_list if x > 0) / len(r1_list) * 100.0, 1) if r1_list else None
        return {
            "seat_query": q,
            "seat_tag": matched_tag,
            "days": days,
            "trade_count": len(trades),
            "total_net_buy": round(total_net, 2),
            "win_rate_1d": win_1d,
            "avg_next_1d_pct": round(sum(r1_list) / len(r1_list), 2) if r1_list else None,
            "avg_next_3d_pct": round(sum(r3_list) / len(r3_list), 2) if r3_list else None,
            "trades": trades[:40],
        }

    async def get_institution_stats(self, *, days: int = 5) -> dict[str, Any]:
        since = datetime.now(SHANGHAI_TZ).date() - timedelta(days=days)
        records = await self.warehouse.query_recent_dragon_tiger(since_date=since, limit=500)
        enriched = await self._enrich_records(records)

        inst_map: dict[str, dict[str, Any]] = defaultdict(
            lambda: {"ts_code": "", "name": "", "appearances": 0, "inst_net_buy": 0.0, "total_net_buy": 0.0, "latest_date": ""}
        )
        hot_money_map: dict[str, dict[str, Any]] = defaultdict(
            lambda: {"ts_code": "", "name": "", "tags": set(), "net_buy": 0.0, "latest_date": ""}
        )

        for rec in enriched:
            if rec.inst_net_buy is not None and rec.inst_net_buy != 0:
                entry = inst_map[rec.ts_code]
                entry["ts_code"] = rec.ts_code
                entry["name"] = rec.name
                entry["appearances"] += 1
                entry["inst_net_buy"] += rec.inst_net_buy
                entry["total_net_buy"] += rec.net_buy or 0
                entry["latest_date"] = max(entry["latest_date"], rec.trade_date.isoformat())

            hm_tags = {
                s.seat_tag
                for s in rec.seats
                if s.direction == "BUY" and s.seat_tag and s.seat_tag not in ("机构", "拉萨散户", "北向")
            }
            if hm_tags:
                effective_net = rec.net_buy if (rec.net_buy is not None and abs(rec.net_buy) > 1e-6) else sum(
                    s.net_amount for s in rec.seats if s.direction == "BUY" and s.seat_tag in hm_tags
                )
                if abs(effective_net) > 1e-6:
                    hm = hot_money_map[rec.ts_code]
                    hm["ts_code"] = rec.ts_code
                    hm["name"] = rec.name
                    hm["tags"].update(hm_tags)
                    hm["net_buy"] += effective_net
                    hm["latest_date"] = max(hm["latest_date"], rec.trade_date.isoformat())

        inst_list = sorted(inst_map.values(), key=lambda x: x["inst_net_buy"], reverse=True)[:15]
        for x in inst_list:
            x["inst_net_buy"] = round(x["inst_net_buy"], 2)
            x["total_net_buy"] = round(x["total_net_buy"], 2)

        hm_list = sorted(
            [
                {**v, "tags": sorted(v["tags"]), "net_buy": round(v["net_buy"], 2)}
                for v in hot_money_map.values()
                if abs(v["net_buy"]) > 1e-6
            ],
            key=lambda x: (len(x["tags"]), x["net_buy"]),
            reverse=True,
        )[:15]

        return {"days": days, "institutions": inst_list, "hot_money": hm_list}

    async def list_seat_tags(self) -> dict[str, Any]:
        custom = await self.sqlite.list_seat_tags()
        builtin = [{"pattern": p, "tag_label": lbl, "builtin": True} for p, lbl in BUILTIN_SEAT_TAGS]
        return {"custom": custom, "builtin": builtin}

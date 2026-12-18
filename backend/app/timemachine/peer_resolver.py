from __future__ import annotations

import asyncio
import logging
import time
from collections.abc import Awaitable, Callable, Iterable
from dataclasses import dataclass
from typing import Any, Optional

import httpx

from app.core.rules import infer_board, normalize_ts_code, split_ts_code
from app.domain.models import Stock
from app.storage.duckdb_store import DuckDBWarehouse
from app.storage.sqlite import SQLiteStore
from app.timemachine.feature_cache import FeatureCacheSnapshot, KlineFeatureCache
from app.timemachine.models import AnalogScope, ScopeCatalogResponse

logger = logging.getLogger(__name__)

MIN_PEERS_WITH_BARS = 5
UPSTREAM_TIMEOUT_SECONDS = 2.5
MAX_CONCEPTS_PER_STOCK = 3
MAX_UPSTREAM_PEERS = 80

GENERIC_CONCEPT_BLOCKLIST: frozenset[str] = frozenset(
    {
        "融资融券",
        "深股通",
        "沪股通",
        "转融券标的",
        "富时罗素",
        "标普概念",
        "MSCI中国",
        "昨日涨停",
        "昨日连板",
        "HS300_",
        "创业板综",
        "机构重仓",
        "百元股",
        "深股通标的",
        "沪股通标的",
        "AB股",
        "AH股",
        "证金持股",
        "深成500",
        "中证500",
        "上证180",
        "上证380",
        "沪深300",
    }
)


@dataclass(slots=True)
class PeerResolutionResult:
    """Resolved peer candidate codes and scope fallback metadata."""

    candidate_codes: Optional[set[str]]
    effective_scope: AnalogScope
    scope_note: str
    resolved_concepts: list[str]
    peer_total: int
    peer_with_bars: int


UpstreamPeerFetcher = Callable[[str, str, str], Awaitable[Optional[dict[str, Any]]]]


def _filter_concepts(concepts: Iterable[str], *, limit: Optional[int] = None) -> list[str]:
    """Strip whitespace, remove generic index/margin tags, and deduplicate preserving order."""
    out: list[str] = []
    seen: set[str] = set()
    for raw in concepts:
        tag = str(raw or "").strip()
        if not tag or tag in GENERIC_CONCEPT_BLOCKLIST or tag in seen:
            continue
        seen.add(tag)
        out.append(tag)
        if limit is not None and len(out) >= limit:
            break
    return out


async def _fetch_stock_concepts_em(canon: str) -> list[str]:
    url = (
        "https://datacenter.eastmoney.com/securities/api/data/v1/get"
        f"?reportName=RPT_F10_CORETHEME_BOARDTYPE"
        f"&columns=SECUCODE,BOARD_NAME,IS_PRECISE"
        f"&filter=(SECUCODE%3D%22{canon}%22)"
    )
    try:
        async with httpx.AsyncClient(timeout=UPSTREAM_TIMEOUT_SECONDS, follow_redirects=True) as client:
            resp = await client.get(url, headers={"Referer": "https://emweb.securities.eastmoney.com/"})
            resp.raise_for_status()
            payload = resp.json()
    except Exception:
        return []

    rows = ((payload.get("result") or {}).get("data")) or []
    if not isinstance(rows, list):
        return []

    precise: list[str] = []
    general: list[str] = []
    for row in rows:
        if not isinstance(row, dict):
            continue
        name = str(row.get("BOARD_NAME") or "").strip()
        if not name or name in GENERIC_CONCEPT_BLOCKLIST:
            continue
        is_precise = str(row.get("IS_PRECISE") or "").strip() == "1"
        (precise if is_precise else general).append(name)

    return _filter_concepts([*precise, *general], limit=MAX_CONCEPTS_PER_STOCK)


async def _fetch_stock_industry_em(canon: str) -> str:
    sym, ex = split_ts_code(canon)
    secid = f"{'1' if ex == 'SH' else '0'}.{sym}"
    try:
        async with httpx.AsyncClient(timeout=UPSTREAM_TIMEOUT_SECONDS, follow_redirects=True) as client:
            resp = await client.get(
                f"https://push2.eastmoney.com/api/qt/stock/get?secid={secid}&fields=f57,f58,f127",
                headers={"Referer": "https://quote.eastmoney.com/"},
            )
            resp.raise_for_status()
            d = (resp.json() or {}).get("data") or {}
            ind = str(d.get("f127") or "").strip()
            if ind and ind != "-":
                return ind
    except (httpx.ConnectError, httpx.TimeoutException):
        # Upstream host unreachable/timed out; avoid burning another timeout via akshare on the same host
        return ""
    except Exception:
        pass

    try:
        import akshare as ak  # type: ignore[import-untyped]

        df = await asyncio.wait_for(
            asyncio.to_thread(ak.stock_individual_info_em, symbol=sym),
            timeout=UPSTREAM_TIMEOUT_SECONDS,
        )
        if df is not None and len(df) > 0:
            for row in df.to_dict("records"):
                if str(row.get("item") or "").strip() == "行业":
                    val = str(row.get("value") or "").strip()
                    if val and val != "-":
                        return val
    except (httpx.ConnectError, httpx.TimeoutException):
        # Upstream host unreachable/timed out; avoid burning another timeout via akshare on the same host
        return ""
    except Exception:
        pass
    return ""


async def _fetch_board_constituents_em(board_type: str, board_name: str) -> list[dict[str, Any]]:
    if not board_name:
        return []
    try:
        import akshare as ak  # type: ignore[import-untyped]

        fn = ak.stock_board_concept_cons_em if board_type == "CONCEPT" else ak.stock_board_industry_cons_em
        df = await asyncio.wait_for(
            asyncio.to_thread(fn, symbol=board_name),
            timeout=UPSTREAM_TIMEOUT_SECONDS,
        )
    except Exception:
        return []

    if df is None or len(df) == 0:
        return []

    peers: list[dict[str, Any]] = []
    for row in df.to_dict("records")[:MAX_UPSTREAM_PEERS]:
        raw_code = str(row.get("代码") or row.get("ts_code") or "").strip()
        if not raw_code:
            continue
        try:
            canon_peer = normalize_ts_code(raw_code)
        except ValueError:
            continue
        entry: dict[str, Any] = {
            "ts_code": canon_peer,
            "name": str(row.get("名称") or canon_peer).strip(),
        }
        if board_type == "CONCEPT":
            entry["concepts"] = [board_name]
        else:
            entry["industry"] = board_name
        peers.append(entry)
    return peers


async def default_upstream_fetcher(
    ts_code: str,
    scope: str,
    sector_name: str,
) -> Optional[dict[str, Any]]:
    """Bounded free-source stock->sector and sector->constituents fetcher via EastMoney/AkShare."""
    canon = normalize_ts_code(ts_code) if ts_code.strip() else ""
    explicit_sector = sector_name.strip()

    concepts: list[str] = []
    industry = ""
    if canon and not explicit_sector:
        if scope == "concept":
            concepts, industry = await asyncio.gather(
                _fetch_stock_concepts_em(canon),
                _fetch_stock_industry_em(canon),
            )
        else:
            industry = await _fetch_stock_industry_em(canon)

    board_type = ""
    board_name = ""
    if scope == "concept":
        board_name = explicit_sector or (concepts[0] if concepts else "")
        if board_name:
            board_type = "CONCEPT"
        elif industry:
            board_type = "INDUSTRY"
            board_name = industry
    else:
        board_name = explicit_sector or industry
        if board_name:
            board_type = "INDUSTRY"

    peers = await _fetch_board_constituents_em(board_type, board_name) if board_type and board_name else []
    if not industry and not concepts and not peers:
        return None

    return {
        "industry": industry,
        "concepts": concepts,
        "board_type": board_type or ("CONCEPT" if scope == "concept" else "INDUSTRY"),
        "board_name": board_name,
        "peers": peers,
    }


class PeerResolver:
    """On-demand peer resolver with single-flight lock, 24h TTL cooldown, and DuckDB write-through."""

    def __init__(
        self,
        warehouse: DuckDBWarehouse,
        sqlite: SQLiteStore,
        cache: KlineFeatureCache,
        *,
        upstream_fetcher: Optional[UpstreamPeerFetcher] = None,
        ttl_seconds: int = 86_400,
    ) -> None:
        self._warehouse = warehouse
        self._sqlite = sqlite
        self._cache = cache
        self._upstream_fetcher: UpstreamPeerFetcher = upstream_fetcher or default_upstream_fetcher
        self._ttl_seconds = max(0, int(ttl_seconds))
        self._locks: dict[tuple[str, str, str], asyncio.Lock] = {}
        self._fetched_at: dict[tuple[str, str, str], float] = {}

    async def resolve(
        self,
        ts_code: str,
        scope: AnalogScope,
        *,
        sector_name: str = "",
        watchlist_group: str = "",
    ) -> PeerResolutionResult:
        """Resolve candidate ts_codes for an analog scope with graceful fallback chain."""
        canon = normalize_ts_code(ts_code)
        snapshot = await self._cache.get_snapshot()

        if scope == "self":
            has_bars = 1 if canon in snapshot.series else 0
            return PeerResolutionResult(
                candidate_codes={canon},
                effective_scope="self",
                scope_note=f"仅对比 {canon} 自身历史走势",
                resolved_concepts=[],
                peer_total=1,
                peer_with_bars=has_bars,
            )

        if scope == "all":
            total = len(snapshot.series)
            return PeerResolutionResult(
                candidate_codes=None,
                effective_scope="all",
                scope_note=f"全市场共 {total} 只本地有K线股票",
                resolved_concepts=[],
                peer_total=total,
                peer_with_bars=total,
            )

        if scope == "watchlist_group":
            return await self._resolve_watchlist_group(watchlist_group, snapshot)

        if scope == "industry":
            return await self._resolve_industry(
                canon,
                sector_name=sector_name.strip(),
                snapshot=snapshot,
                resolved_concepts=[],
                fallback_from_concept=False,
                concept_peer_total=0,
                concept_peer_bars=0,
            )

        return await self._resolve_concept(canon, sector_name=sector_name.strip(), snapshot=snapshot)

    async def list_scopes(self) -> ScopeCatalogResponse:
        """Return available local industries, concepts, hot concepts, watchlist groups, and bar counts."""
        industries, raw_concepts = await self._warehouse.list_distinct_industries_and_concepts()
        raw_hot = await self._warehouse.list_hot_concept_names()
        watchlist_items = await self._sqlite.list_watchlist()
        snapshot = await self._cache.get_snapshot()

        concepts = _filter_concepts(raw_concepts)
        hot_concepts = _filter_concepts(raw_hot)
        watchlist_groups = list(
            dict.fromkeys(
                str(item.get("group_name") or "").strip()
                for item in watchlist_items
                if str(item.get("group_name") or "").strip()
            )
        )
        max_td = snapshot.watermark[1].isoformat() if snapshot.watermark[1] is not None else None

        return ScopeCatalogResponse(
            industries=industries,
            concepts=concepts,
            hot_concepts=hot_concepts,
            watchlist_groups=watchlist_groups,
            local_stock_count=len(snapshot.series),
            local_bar_rows=snapshot.total_bars,
            max_trade_date=max_td,
        )

    async def _resolve_watchlist_group(
        self,
        watchlist_group: str,
        snapshot: FeatureCacheSnapshot,
    ) -> PeerResolutionResult:
        group = watchlist_group.strip()
        items = await self._sqlite.list_watchlist(group_name=group or None)
        raw_codes: set[str] = set()
        for item in items:
            raw_code = str(item.get("ts_code") or "").strip()
            if not raw_code:
                continue
            try:
                raw_codes.add(normalize_ts_code(raw_code))
            except ValueError:
                continue

        with_bars = {code for code in raw_codes if code in snapshot.series}
        if with_bars:
            label = f"「{group}」" if group else "全部自选股"
            return PeerResolutionResult(
                candidate_codes=with_bars,
                effective_scope="watchlist_group",
                scope_note=f"已匹配自选分组{label}（共 {len(raw_codes)} 只，本地有K线 {len(with_bars)} 只）",
                resolved_concepts=[],
                peer_total=len(raw_codes),
                peer_with_bars=len(with_bars),
            )

        all_count = len(snapshot.series)
        label = f"「{group}」" if group else "自选股"
        return PeerResolutionResult(
            candidate_codes=None,
            effective_scope="all",
            scope_note=f"自选分组{label}暂无本地有K线股票（共 {len(raw_codes)} 只），已回退至全市场（共 {all_count} 只）",
            resolved_concepts=[],
            peer_total=all_count,
            peer_with_bars=all_count,
        )

    async def _collect_concept_peers(
        self,
        concepts: list[str],
        series_keys: set[str],
    ) -> tuple[set[str], set[str]]:
        if not concepts:
            return set(), set()
        lists = await asyncio.gather(
            *(self._warehouse.get_stock_codes_by_sector(concept=c) for c in concepts)
        )
        all_codes: set[str] = set()
        for codes in lists:
            all_codes.update(codes)
        return all_codes, (all_codes & series_keys)

    async def _resolve_concept(
        self,
        canon: str,
        *,
        sector_name: str,
        snapshot: FeatureCacheSnapshot,
    ) -> PeerResolutionResult:
        stock = await self._warehouse.get_stock(canon)
        series_keys = set(snapshot.series.keys())
        target_concepts = (
            [sector_name]
            if sector_name
            else _filter_concepts(stock.concepts if stock else [], limit=MAX_CONCEPTS_PER_STOCK)
        )
        peer_all, peer_bars = await self._collect_concept_peers(target_concepts, series_keys)

        if not target_concepts or len(peer_bars) < MIN_PEERS_WITH_BARS:
            cache_key = ("concept", "" if sector_name else canon, sector_name)
            fetched = await self._fetch_and_write_through(canon, "concept", sector_name, cache_key)
            if fetched:
                snapshot = await self._cache.get_snapshot()
                series_keys = set(snapshot.series.keys())
                stock = await self._warehouse.get_stock(canon)
                target_concepts = (
                    [sector_name]
                    if sector_name
                    else _filter_concepts(stock.concepts if stock else [], limit=MAX_CONCEPTS_PER_STOCK)
                )
                peer_all, peer_bars = await self._collect_concept_peers(target_concepts, series_keys)

        if target_concepts and len(peer_bars) >= MIN_PEERS_WITH_BARS:
            joined = "、".join(target_concepts)
            return PeerResolutionResult(
                candidate_codes=peer_bars,
                effective_scope="concept",
                scope_note=f"已匹配概念「{joined}」（同行 {len(peer_all)} 只，本地有K线 {len(peer_bars)} 只）",
                resolved_concepts=target_concepts,
                peer_total=len(peer_all),
                peer_with_bars=len(peer_bars),
            )

        return await self._resolve_industry(
            canon,
            sector_name="",
            snapshot=snapshot,
            resolved_concepts=target_concepts,
            fallback_from_concept=True,
            concept_peer_total=len(peer_all),
            concept_peer_bars=len(peer_bars),
        )

    async def _resolve_industry(
        self,
        canon: str,
        *,
        sector_name: str,
        snapshot: FeatureCacheSnapshot,
        resolved_concepts: list[str],
        fallback_from_concept: bool,
        concept_peer_total: int,
        concept_peer_bars: int,
    ) -> PeerResolutionResult:
        stock = await self._warehouse.get_stock(canon)
        series_keys = set(snapshot.series.keys())
        target_ind = sector_name or (stock.industry.strip() if stock else "")

        peer_all: set[str] = set()
        peer_bars: set[str] = set()
        if target_ind:
            peer_all = set(await self._warehouse.get_stock_codes_by_sector(industry=target_ind))
            peer_bars = peer_all & series_keys

        if not target_ind or len(peer_bars) < MIN_PEERS_WITH_BARS:
            cache_key = ("industry", "" if sector_name else canon, sector_name or target_ind)
            fetched = await self._fetch_and_write_through(
                canon,
                "industry",
                sector_name or target_ind,
                cache_key,
            )
            if fetched:
                snapshot = await self._cache.get_snapshot()
                series_keys = set(snapshot.series.keys())
                stock = await self._warehouse.get_stock(canon)
                target_ind = sector_name or (stock.industry.strip() if stock else "")
                if target_ind:
                    peer_all = set(await self._warehouse.get_stock_codes_by_sector(industry=target_ind))
                    peer_bars = peer_all & series_keys

        if target_ind and len(peer_bars) >= MIN_PEERS_WITH_BARS:
            if fallback_from_concept:
                concept_label = "、".join(resolved_concepts) if resolved_concepts else "未识别"
                note = (
                    f"概念「{concept_label}」同行不足{MIN_PEERS_WITH_BARS}只"
                    f"（本地有K线 {concept_peer_bars}/{concept_peer_total} 只），"
                    f"已回退至同行业「{target_ind}」（同行 {len(peer_all)} 只，本地有K线 {len(peer_bars)} 只）"
                )
            else:
                note = f"已匹配行业「{target_ind}」（同行 {len(peer_all)} 只，本地有K线 {len(peer_bars)} 只）"
            return PeerResolutionResult(
                candidate_codes=peer_bars,
                effective_scope="industry",
                scope_note=note,
                resolved_concepts=resolved_concepts,
                peer_total=len(peer_all),
                peer_with_bars=len(peer_bars),
            )

        all_count = len(snapshot.series)
        ind_label = target_ind or "未识别"
        if fallback_from_concept:
            concept_label = "、".join(resolved_concepts) if resolved_concepts else "未识别"
            note = (
                f"概念「{concept_label}」（{concept_peer_bars}/{concept_peer_total} 只）"
                f"及行业「{ind_label}」（{len(peer_bars)}/{len(peer_all)} 只）"
                f"本地有K线同行均不足{MIN_PEERS_WITH_BARS}只，已回退至全市场（共 {all_count} 只）"
            )
        else:
            note = (
                f"行业「{ind_label}」本地有K线同行不足{MIN_PEERS_WITH_BARS}只"
                f"（{len(peer_bars)}/{len(peer_all)} 只），已回退至全市场（共 {all_count} 只）"
            )
        return PeerResolutionResult(
            candidate_codes=None,
            effective_scope="all",
            scope_note=note,
            resolved_concepts=resolved_concepts,
            peer_total=all_count,
            peer_with_bars=all_count,
        )

    async def _fetch_and_write_through(
        self,
        canon: str,
        req_scope: str,
        req_sector: str,
        cache_key: tuple[str, str, str],
    ) -> bool:
        prior_ts = self._fetched_at.get(cache_key)
        lock = self._locks.setdefault(cache_key, asyncio.Lock())
        async with lock:
            now = time.monotonic()
            last = self._fetched_at.get(cache_key)
            if last is not None and (now - last) < self._ttl_seconds:
                # Re-read local state if a concurrent caller refreshed DuckDB while we waited on the lock.
                return last != prior_ts

            payload: Optional[dict[str, Any]] = None
            try:
                payload = await asyncio.wait_for(
                    self._upstream_fetcher(canon, req_scope, req_sector),
                    timeout=UPSTREAM_TIMEOUT_SECONDS,
                )
            except Exception as exc:
                logger.warning(
                    "PeerResolver upstream fetch degraded gracefully (%s, %s, %s): %s",
                    canon,
                    req_scope,
                    req_sector,
                    exc,
                )
                return False
            finally:
                self._fetched_at[cache_key] = time.monotonic()

            if not isinstance(payload, dict):
                return False

            wrote = await self._write_through_payload(canon, req_scope, req_sector, payload)
            if wrote:
                self._cache.invalidate()
            return wrote

    async def _write_through_payload(
        self,
        canon: str,
        req_scope: str,
        req_sector: str,
        payload: dict[str, Any],
    ) -> bool:
        explicit_sector = req_sector.strip()
        board_type = str(payload.get("board_type") or "").strip().upper()
        board_name = str(
            payload.get("board_name") or payload.get("sector_name") or explicit_sector
        ).strip()
        payload_ind = str(payload.get("industry") or "").strip()
        payload_concepts = _filter_concepts(payload.get("concepts") or [], limit=MAX_CONCEPTS_PER_STOCK)

        is_concept = board_type == "CONCEPT" or (not board_type and req_scope == "concept")

        # Merge target (only when resolving target's own profile) + peers by canonical ts_code.
        # When an explicit sector_name is requested, do NOT stamp it onto canon unless canon itself
        # is returned inside peers.
        merged: dict[str, tuple[str, str, list[str]]] = {}

        if not explicit_sector:
            if (
                is_concept
                and board_name
                and board_name not in GENERIC_CONCEPT_BLOCKLIST
                and board_name not in payload_concepts
            ):
                payload_concepts = _filter_concepts(
                    [board_name, *payload_concepts],
                    limit=MAX_CONCEPTS_PER_STOCK,
                )
            if payload_ind or payload_concepts:
                merged[canon] = ("", payload_ind, list(payload_concepts))

        board_concept_tag = (
            [board_name]
            if (is_concept and board_name and board_name not in GENERIC_CONCEPT_BLOCKLIST)
            else []
        )
        board_ind_tag = board_name if (not is_concept and board_name) else payload_ind

        for item in payload.get("peers") or []:
            if not isinstance(item, dict):
                continue
            raw_code = str(item.get("ts_code") or item.get("code") or "").strip()
            if not raw_code:
                continue
            try:
                peer_code = normalize_ts_code(raw_code)
            except ValueError:
                continue

            peer_name = str(item.get("name") or "").strip()
            raw_peer_ind = str(item.get("industry") or "").strip()
            peer_ind = raw_peer_ind or (board_ind_tag if not is_concept else "")
            peer_concepts = _filter_concepts(
                [*(item.get("concepts") or []), *board_concept_tag]
            )

            prev_name, prev_ind, prev_cons = merged.get(peer_code, ("", "", []))
            merged[peer_code] = (
                peer_name or prev_name,
                peer_ind or prev_ind,
                list(dict.fromkeys([*prev_cons, *peer_concepts])),
            )

        if not merged:
            return False

        codes = list(merged.keys())
        existing_rows = await asyncio.gather(*(self._warehouse.get_stock(c) for c in codes))

        new_stocks: list[Stock] = []
        updates: list[tuple[str, str, list[str]]] = []
        for code, existing in zip(codes, existing_rows, strict=True):
            p_name, p_ind, p_cons = merged[code]
            if existing is None:
                sym, ex = split_ts_code(code)
                new_stocks.append(
                    Stock(
                        ts_code=code,
                        symbol=sym,
                        name=p_name or code,
                        exchange=ex,
                        board=infer_board(code),
                        industry=p_ind,
                        concepts=p_cons,
                    )
                )
            elif p_ind or p_cons:
                updates.append((code, p_ind, p_cons))

        written = 0
        if new_stocks:
            written += await self._warehouse.upsert_stocks(new_stocks)
        if updates:
            written += await self._warehouse.update_stock_sector_metadata(updates)
        return written > 0

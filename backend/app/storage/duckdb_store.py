from __future__ import annotations

import asyncio
import json
import logging
import math
import re
import statistics
from datetime import date, datetime, time, timedelta
from math import prod
from pathlib import Path
from typing import Any, Literal, Optional, Sequence

import duckdb

from app.core.calendar import SHANGHAI_TZ, TradingCalendar
from app.core.rules import normalize_ts_code
from app.domain.models import (
    DailyBar,
    DailyValuationSnapshot,
    DragonTigerRecord,
    DragonTigerSeat,
    FundFlow,
    LimitUpItem,
    NewsItem,
    QuarterlyFinancial,
    RevenueSegment,
    SectorQuote,
    Stock,
    StockFinancialReport,
)

logger = logging.getLogger(__name__)
_MARKET_HISTORY_TABLES = {"sector_quotes", "limit_up_items", "fund_flows"}


class DuckDBWarehouse:
    """Single-process embedded DuckDB warehouse with serialized writes and concurrent cursor reads."""

    def __init__(self, db_path: Path, *, calendar: TradingCalendar | None = None) -> None:
        self.db_path = db_path
        self.calendar = calendar or TradingCalendar()
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._conn: duckdb.DuckDBPyConnection = duckdb.connect(str(self.db_path))
        self._write_lock = asyncio.Lock()

    def init_schema(self) -> None:
        cur = self._conn.cursor()
        try:
            cur.execute(
                """
                CREATE TABLE IF NOT EXISTS stocks (
                    ts_code VARCHAR PRIMARY KEY,
                    symbol VARCHAR NOT NULL,
                    name VARCHAR NOT NULL,
                    exchange VARCHAR NOT NULL,
                    board VARCHAR NOT NULL,
                    industry VARCHAR DEFAULT '',
                    concepts_json VARCHAR DEFAULT '[]',
                    list_date DATE,
                    is_st BOOLEAN DEFAULT FALSE,
                    status VARCHAR DEFAULT 'LISTED',
                    total_mv DOUBLE,
                    circ_mv DOUBLE,
                    pe_ttm DOUBLE,
                    pb DOUBLE
                );

                CREATE TABLE IF NOT EXISTS daily_bars (
                    ts_code VARCHAR NOT NULL,
                    trade_date DATE NOT NULL,
                    open DOUBLE NOT NULL,
                    high DOUBLE NOT NULL,
                    low DOUBLE NOT NULL,
                    close DOUBLE NOT NULL,
                    pre_close DOUBLE NOT NULL,
                    change_pct DOUBLE NOT NULL,
                    volume DOUBLE NOT NULL,
                    amount DOUBLE,
                    turnover_rate DOUBLE,
                    adj_factor DOUBLE DEFAULT 1.0,
                    PRIMARY KEY (ts_code, trade_date)
                );

                CREATE TABLE IF NOT EXISTS daily_valuation_snapshots (
                    ts_code VARCHAR NOT NULL,
                    trade_date DATE NOT NULL,
                    total_mv DOUBLE,
                    circ_mv DOUBLE,
                    pe_ttm DOUBLE,
                    pb DOUBLE,
                    is_st BOOLEAN DEFAULT FALSE,
                    PRIMARY KEY (ts_code, trade_date)
                );

                CREATE TABLE IF NOT EXISTS sector_quotes (
                    sector_code VARCHAR NOT NULL,
                    name VARCHAR NOT NULL,
                    sector_type VARCHAR NOT NULL,
                    trade_date DATE NOT NULL,
                    change_pct DOUBLE NOT NULL,
                    amount DOUBLE DEFAULT 0,
                    net_inflow DOUBLE,
                    up_count INTEGER DEFAULT 0,
                    down_count INTEGER DEFAULT 0,
                    limit_up_count INTEGER,
                    leader_ts_code VARCHAR,
                    leader_name VARCHAR,
                    leader_change_pct DOUBLE,
                    constituents_json VARCHAR DEFAULT '[]',
                    PRIMARY KEY (sector_code, trade_date)
                );

                CREATE TABLE IF NOT EXISTS fund_flows (
                    target_type VARCHAR NOT NULL,
                    target_code VARCHAR NOT NULL,
                    target_name VARCHAR DEFAULT '',
                    trade_date DATE NOT NULL,
                    ts TIMESTAMP NOT NULL,
                    main_net_inflow DOUBLE NOT NULL,
                    super_large_net DOUBLE,
                    large_net DOUBLE,
                    medium_net DOUBLE,
                    small_net DOUBLE,
                    main_net_ratio DOUBLE,
                    PRIMARY KEY (target_type, target_code, trade_date)
                );

                CREATE TABLE IF NOT EXISTS limit_up_items (
                    ts_code VARCHAR NOT NULL,
                    trade_date DATE NOT NULL,
                    name VARCHAR NOT NULL,
                    price DOUBLE DEFAULT 0,
                    change_pct DOUBLE DEFAULT 0,
                    first_seal_time VARCHAR,
                    last_seal_time VARCHAR,
                    open_times INTEGER,
                    consecutive_days INTEGER DEFAULT 1,
                    board_type VARCHAR,
                    seal_amount DOUBLE,
                    reason_tags_json VARCHAR DEFAULT '[]',
                    status VARCHAR DEFAULT 'SEALED',
                    PRIMARY KEY (ts_code, trade_date)
                );

                CREATE TABLE IF NOT EXISTS financial_reports (
                    ts_code VARCHAR NOT NULL,
                    report_period VARCHAR NOT NULL,
                    revenue DOUBLE NOT NULL,
                    revenue_yoy DOUBLE,
                    net_profit DOUBLE NOT NULL,
                    net_profit_yoy DOUBLE,
                    deducted_net_profit DOUBLE,
                    gross_margin DOUBLE,
                    net_margin DOUBLE,
                    roe DOUBLE,
                    ocf_to_net_profit DOUBLE,
                    debt_ratio DOUBLE,
                    guidance_summary VARCHAR,
                    quarters_json VARCHAR DEFAULT '[]',
                    segments_json VARCHAR DEFAULT '[]',
                    PRIMARY KEY (ts_code, report_period)
                );

                CREATE TABLE IF NOT EXISTS news_items (
                    news_id VARCHAR PRIMARY KEY,
                    news_type VARCHAR NOT NULL,
                    source VARCHAR NOT NULL,
                    published_at TIMESTAMP NOT NULL,
                    title VARCHAR NOT NULL,
                    content VARCHAR DEFAULT '',
                    related_codes_json VARCHAR DEFAULT '[]',
                    related_sectors_json VARCHAR DEFAULT '[]',
                    sentiment_hint VARCHAR
                );

                CREATE TABLE IF NOT EXISTS dragon_tiger_records (
                    ts_code VARCHAR NOT NULL,
                    trade_date DATE NOT NULL,
                    name VARCHAR NOT NULL,
                    close DOUBLE DEFAULT 0,
                    change_pct DOUBLE DEFAULT 0,
                    reason VARCHAR DEFAULT '',
                    buy_total DOUBLE DEFAULT 0,
                    sell_total DOUBLE DEFAULT 0,
                    net_buy DOUBLE DEFAULT 0,
                    inst_net_buy DOUBLE,
                    seats_json VARCHAR DEFAULT '[]',
                    PRIMARY KEY (ts_code, trade_date)
                );
                """
            )
            for table in sorted(_MARKET_HISTORY_TABLES):
                cur.execute(f"ALTER TABLE {table} ADD COLUMN IF NOT EXISTS date_basis VARCHAR")
                cur.execute(f"ALTER TABLE {table} ADD COLUMN IF NOT EXISTS source VARCHAR")
            cur.execute("ALTER TABLE daily_bars ALTER COLUMN amount DROP NOT NULL")
            cur.execute("ALTER TABLE financial_reports ADD COLUMN IF NOT EXISTS announcement_date DATE")
        finally:
            cur.close()

    def close(self) -> None:
        self._conn.close()

    # ---------- Serialized Writes ----------
    async def upsert_stocks(self, stocks: list[Stock]) -> int:
        if not stocks:
            return 0
        # Deduplicate by ts_code (keeping last) so multi-row INSERT ... ON CONFLICT never hits duplicate PKs in one batch
        deduped: dict[str, Stock] = {s.ts_code: s for s in stocks}
        rows = [
            (
                s.ts_code, s.symbol, s.name, s.exchange, s.board, s.industry,
                json.dumps(s.concepts, ensure_ascii=False), s.list_date, s.is_st,
                s.status, s.total_mv, s.circ_mv, s.pe_ttm, s.pb,
            )
            for s in deduped.values()
        ]
        async with self._write_lock:
            return await asyncio.to_thread(self._bulk_upsert_stocks, rows)

    def _bulk_upsert_stocks(self, rows: list[tuple[Any, ...]], batch_size: int = 500) -> int:
        cur = self._conn.cursor()
        try:
            cur.execute("BEGIN TRANSACTION")
            row_placeholder = "(" + ",".join(["?"] * 14) + ")"
            for i in range(0, len(rows), batch_size):
                chunk = rows[i : i + batch_size]
                placeholders = ",".join([row_placeholder] * len(chunk))
                params = [val for row in chunk for val in row]
                cur.execute(
                    f"""
                    INSERT INTO stocks (
                        ts_code, symbol, name, exchange, board, industry, concepts_json,
                        list_date, is_st, status, total_mv, circ_mv, pe_ttm, pb
                    ) VALUES {placeholders}
                    ON CONFLICT (ts_code) DO UPDATE SET
                        symbol = excluded.symbol,
                        name = CASE WHEN excluded.name <> '' THEN excluded.name ELSE stocks.name END,
                        exchange = excluded.exchange,
                        board = excluded.board,
                        industry = CASE WHEN excluded.industry <> '' THEN excluded.industry ELSE stocks.industry END,
                        concepts_json = CASE WHEN excluded.concepts_json NOT IN ('', '[]') THEN excluded.concepts_json ELSE stocks.concepts_json END,
                        list_date = COALESCE(excluded.list_date, stocks.list_date),
                        is_st = excluded.is_st,
                        status = excluded.status,
                        total_mv = COALESCE(excluded.total_mv, stocks.total_mv),
                        circ_mv = COALESCE(excluded.circ_mv, stocks.circ_mv),
                        pe_ttm = COALESCE(excluded.pe_ttm, stocks.pe_ttm),
                        pb = COALESCE(excluded.pb, stocks.pb)
                    """,
                    params,
                )
            cur.execute("COMMIT")
            return len(rows)
        except Exception:
            try:
                cur.execute("ROLLBACK")
            except Exception:
                pass
            raise
        finally:
            cur.close()

    async def upsert_daily_bars(self, bars: list[DailyBar]) -> int:
        if not bars:
            return 0
        rows = [
            (
                b.ts_code, b.trade_date, b.open, b.high, b.low, b.close, b.pre_close,
                b.change_pct, b.volume, b.amount, b.turnover_rate, b.adj_factor,
            )
            for b in bars
        ]
        return await self._bulk_rows("daily_bars", rows)

    async def query_closes_on_date(self, trade_date: date) -> dict[str, float]:
        def read() -> dict[str, float]:
            cur = self._conn.cursor()
            try:
                rows = cur.execute(
                    "SELECT ts_code, close FROM daily_bars WHERE trade_date = ? AND close > 0",
                    [trade_date],
                ).fetchall()
                return {str(code): float(close) for code, close in rows}
            finally:
                cur.close()

        return await asyncio.to_thread(read)

    async def query_valuation_min_dates(self) -> dict[str, date]:
        def read() -> dict[str, date]:
            cur = self._conn.cursor()
            try:
                rows = cur.execute(
                    "SELECT ts_code, MIN(trade_date) FROM daily_valuation_snapshots GROUP BY ts_code"
                ).fetchall()
                return {str(code): day for code, day in rows if day is not None}
            finally:
                cur.close()

        return await asyncio.to_thread(read)

    async def query_daily_bar_bounds(self) -> dict[str, tuple[date, date, int]]:
        def read() -> dict[str, tuple[date, date, int]]:
            cur = self._conn.cursor()
            try:
                rows = cur.execute(
                    "SELECT ts_code, MIN(trade_date), MAX(trade_date), COUNT(*) FROM daily_bars GROUP BY ts_code"
                ).fetchall()
                return {
                    str(code): (min_d, max_d, int(cnt))
                    for code, min_d, max_d, cnt in rows
                    if min_d is not None and max_d is not None
                }
            finally:
                cur.close()

        return await asyncio.to_thread(read)

    async def _bulk_rows(self, table: str, rows: list[tuple], conflict: str = "") -> int:
        if not rows:
            return 0
        # Bind columns once per batch instead of executing one statement per trading day.
        columns = [list(column) for column in zip(*rows)]
        verb = "INSERT" if conflict else "INSERT OR REPLACE"
        sql = f"{verb} INTO {table} SELECT " + ", ".join("unnest(?)" for _ in columns) + " " + conflict

        def write() -> int:
            cur = self._conn.cursor()
            try:
                cur.execute(sql, columns)
                return len(rows)
            finally:
                cur.close()

        async with self._write_lock:
            return await asyncio.to_thread(write)

    async def upsert_valuation_snapshots(self, snaps: list[DailyValuationSnapshot]) -> int:
        if not snaps:
            return 0
        rows = [(s.ts_code, s.trade_date, s.total_mv, s.circ_mv, s.pe_ttm, s.pb, s.is_st) for s in snaps]
        fields = ("total_mv", "circ_mv", "pe_ttm", "pb", "is_st")
        updates = ", ".join(f"{f}=COALESCE(excluded.{f}, daily_valuation_snapshots.{f})" for f in fields)
        return await self._bulk_rows("daily_valuation_snapshots", rows,
                                     "ON CONFLICT (ts_code, trade_date) DO UPDATE SET " + updates)

    def _verified_rows(self, rows: list[Any], table: str) -> list[Any]:
        accepted = [
            row for row in rows
            if row.date_basis in ("upstream", "verified_request")
            and row.trade_date is not None and self.calendar.is_trading_day(row.trade_date)
        ]
        rejected = len(rows) - len(accepted)
        if rejected:
            dates = sorted({str(row.trade_date) for row in rows})
            logger.info("Skipped %s unverified %s rows (batch dates %s)", rejected, table, dates)
        return accepted

    async def known_board_codes(self, sector_type: str) -> dict[str, str]:
        # Old snapshots provide identifiers only, never historical measurements.
        def read():
            cur = self._conn.cursor()
            try:
                return dict(cur.execute(
                    "SELECT DISTINCT sector_code, name FROM sector_quotes "
                    "WHERE sector_type = ? AND regexp_full_match(sector_code, 'BK[0-9]+')",
                    [sector_type],
                ).fetchall())
            finally:
                cur.close()
        return await asyncio.to_thread(read)

    async def upsert_sector_quotes(self, sectors: list[SectorQuote], *, source: str | None = None, history_only: bool = False) -> int:
        rows = [
            (
                s.sector_code, s.name, s.sector_type, s.trade_date, s.change_pct, s.amount,
                s.net_inflow, s.up_count, s.down_count, s.limit_up_count,
                s.leader_ts_code, s.leader_name, s.leader_change_pct,
                json.dumps(s.constituents, ensure_ascii=False), s.date_basis, source,
            )
            for s in self._verified_rows(sectors, "sector_quotes")
        ]
        if history_only:
            return await self._bulk_rows("sector_quotes", rows, """
                ON CONFLICT (sector_code, trade_date) DO UPDATE SET
                change_pct = excluded.change_pct, date_basis = excluded.date_basis, source = excluded.source,
                amount = COALESCE(excluded.amount, sector_quotes.amount)
                WHERE sector_quotes.date_basis IN ('upstream', 'verified_request')
            """)
        async with self._write_lock:
            return await asyncio.to_thread(self._exec_many, """
                INSERT OR REPLACE INTO sector_quotes VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """, rows)

    async def upsert_fund_flows(self, flows: list[FundFlow], *, source: str | None = None) -> int:
        rows = [
            (
                f.target_type, f.target_code, f.target_name, f.trade_date,
                self._to_shanghai_naive(f.timestamp), f.main_net_inflow,
                f.super_large_net, f.large_net, f.medium_net, f.small_net, f.main_net_ratio, f.date_basis, source,
            )
            for f in self._verified_rows(flows, "fund_flows") if f.main_net_inflow is not None
        ]
        async with self._write_lock:
            return await asyncio.to_thread(self._exec_many, """
                INSERT OR REPLACE INTO fund_flows VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """, rows)

    async def upsert_limit_ups(self, items: list[LimitUpItem], *, source: str | None = None) -> int:
        rows = [
            (
                it.ts_code, it.trade_date, it.name, it.price, it.change_pct,
                it.first_seal_time, it.last_seal_time, it.open_times, it.consecutive_days,
                it.board_type, it.seal_amount, json.dumps(it.reason_tags, ensure_ascii=False), it.status,
                it.date_basis, source,
            )
            for it in self._verified_rows(items, "limit_up_items")
        ]
        async with self._write_lock:
            return await asyncio.to_thread(self._exec_many, """
                INSERT OR REPLACE INTO limit_up_items VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """, rows)

    async def upsert_financial_report(self, rep: StockFinancialReport) -> int:
        return await self.upsert_financial_reports([rep])

    async def upsert_financial_reports(self, reports: list[StockFinancialReport]) -> int:
        rows = [
            (
                rep.ts_code, rep.report_period, rep.revenue, rep.revenue_yoy,
                rep.net_profit, rep.net_profit_yoy, rep.deducted_net_profit,
                rep.gross_margin, rep.net_margin, rep.roe, rep.ocf_to_net_profit,
                rep.debt_ratio, rep.guidance_summary,
                json.dumps([q.model_dump() for q in rep.quarters], ensure_ascii=False),
                json.dumps([s.model_dump() for s in rep.revenue_segments], ensure_ascii=False),
                rep.announcement_date,
            )
            for rep in reports
        ]
        async with self._write_lock:
            return await asyncio.to_thread(self._exec_many, """
                INSERT INTO financial_reports VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT (ts_code, report_period) DO UPDATE SET
                    revenue = excluded.revenue,
                    revenue_yoy = COALESCE(excluded.revenue_yoy, financial_reports.revenue_yoy),
                    net_profit = excluded.net_profit,
                    net_profit_yoy = COALESCE(excluded.net_profit_yoy, financial_reports.net_profit_yoy),
                    deducted_net_profit = COALESCE(excluded.deducted_net_profit, financial_reports.deducted_net_profit),
                    gross_margin = COALESCE(excluded.gross_margin, financial_reports.gross_margin),
                    net_margin = COALESCE(excluded.net_margin, financial_reports.net_margin),
                    roe = COALESCE(excluded.roe, financial_reports.roe),
                    ocf_to_net_profit = COALESCE(excluded.ocf_to_net_profit, financial_reports.ocf_to_net_profit),
                    debt_ratio = COALESCE(excluded.debt_ratio, financial_reports.debt_ratio),
                    guidance_summary = COALESCE(excluded.guidance_summary, financial_reports.guidance_summary),
                    quarters_json = CASE WHEN excluded.quarters_json = '[]' THEN financial_reports.quarters_json ELSE excluded.quarters_json END,
                    segments_json = CASE WHEN excluded.segments_json = '[]' THEN financial_reports.segments_json ELSE excluded.segments_json END,
                    announcement_date = COALESCE(excluded.announcement_date, financial_reports.announcement_date)
            """, rows)

    async def upsert_news(self, items: list[NewsItem]) -> int:
        if not items:
            return 0
        rows = [
            (
                n.news_id, n.news_type, n.source, self._to_shanghai_naive(n.published_at),
                n.title, n.content, json.dumps(n.related_codes, ensure_ascii=False),
                json.dumps(n.related_sectors, ensure_ascii=False), n.sentiment_hint,
            )
            for n in items
        ]
        async with self._write_lock:
            return await asyncio.to_thread(self._exec_many, """
                INSERT OR REPLACE INTO news_items VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            """, rows)

    async def upsert_dragon_tiger(self, records: list[DragonTigerRecord]) -> int:
        if not records:
            return 0
        rows = [
            (
                r.ts_code,
                r.trade_date,
                r.name,
                r.close,
                r.change_pct,
                r.reason,
                r.buy_total,
                r.sell_total,
                r.net_buy,
                r.inst_net_buy,
                json.dumps([s.model_dump() for s in r.seats], ensure_ascii=False),
            )
            for r in records
        ]
        async with self._write_lock:
            return await asyncio.to_thread(
                self._exec_many,
                """
                INSERT INTO dragon_tiger_records VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT (ts_code, trade_date) DO UPDATE SET
                    name = excluded.name,
                    close = CASE WHEN excluded.close > 0 THEN excluded.close ELSE dragon_tiger_records.close END,
                    change_pct = COALESCE(excluded.change_pct, dragon_tiger_records.change_pct),
                    reason = CASE WHEN excluded.reason <> '' THEN excluded.reason ELSE dragon_tiger_records.reason END,
                    buy_total = COALESCE(excluded.buy_total, dragon_tiger_records.buy_total),
                    sell_total = COALESCE(excluded.sell_total, dragon_tiger_records.sell_total),
                    net_buy = COALESCE(excluded.net_buy, dragon_tiger_records.net_buy),
                    inst_net_buy = COALESCE(excluded.inst_net_buy, dragon_tiger_records.inst_net_buy),
                    seats_json = CASE WHEN excluded.seats_json = '[]' THEN dragon_tiger_records.seats_json ELSE excluded.seats_json END
                """,
                rows,
            )

    @staticmethod
    def _to_shanghai_naive(dt: datetime) -> datetime:
        if dt.tzinfo is not None:
            return dt.astimezone(SHANGHAI_TZ).replace(tzinfo=None)
        return dt

    def _exec_many(self, sql: str, rows: list[tuple[Any, ...]]) -> int:
        if not rows:
            return 0
        cur = self._conn.cursor()
        try:
            cur.execute("BEGIN TRANSACTION")
            cur.executemany(sql, rows)
            cur.execute("COMMIT")
            return len(rows)
        except Exception:
            try:
                cur.execute("ROLLBACK")
            except Exception:
                pass
            raise
        finally:
            cur.close()

    # ---------- Concurrent Cursor Reads ----------
    async def query_stocks(
        self,
        *,
        search: str = "",
        industry: str = "",
        board: str = "",
        limit: int = 100,
        offset: int = 0,
    ) -> list[Stock]:
        def _run() -> list[Stock]:
            cur = self._conn.cursor()
            try:
                where: list[str] = ["status = 'LISTED'"]
                params: list[Any] = []
                if search.strip():
                    kw = f"%{search.strip()}%"
                    where.append("(ts_code ILIKE ? OR name ILIKE ? OR industry ILIKE ? OR concepts_json ILIKE ?)")
                    params.extend([kw, kw, kw, kw])
                if industry.strip():
                    where.append("industry = ?")
                    params.append(industry.strip())
                if board.strip() and board.strip().upper() != "ALL":
                    where.append("board = ?")
                    params.append(board.strip().upper())
                sql = (
                    "SELECT ts_code, symbol, name, exchange, board, industry, concepts_json, "
                    "list_date, is_st, status, total_mv, circ_mv, pe_ttm, pb "
                    f"FROM stocks WHERE {' AND '.join(where)} ORDER BY COALESCE(total_mv, 0) DESC LIMIT ? OFFSET ?"
                )
                params.extend([limit, offset])
                rows = cur.execute(sql, params).fetchall()
                return [self._row_to_stock(r) for r in rows]
            finally:
                cur.close()

        return await asyncio.to_thread(_run)

    async def get_stock(self, ts_code: str) -> Optional[Stock]:
        canon = normalize_ts_code(ts_code)

        def _run() -> Optional[Stock]:
            cur = self._conn.cursor()
            try:
                row = cur.execute(
                    "SELECT ts_code, symbol, name, exchange, board, industry, concepts_json, "
                    "list_date, is_st, status, total_mv, circ_mv, pe_ttm, pb FROM stocks WHERE ts_code = ?",
                    [canon],
                ).fetchone()
                return self._row_to_stock(row) if row else None
            finally:
                cur.close()

        return await asyncio.to_thread(_run)

    async def count_stocks(self, *, search: str = "", industry: str = "", board: str = "") -> int:
        def _run() -> int:
            cur = self._conn.cursor()
            try:
                where: list[str] = ["status = 'LISTED'"]
                params: list[Any] = []
                if search.strip():
                    kw = f"%{search.strip()}%"
                    where.append("(ts_code ILIKE ? OR name ILIKE ? OR industry ILIKE ? OR concepts_json ILIKE ?)")
                    params.extend([kw, kw, kw, kw])
                if industry.strip():
                    where.append("industry = ?")
                    params.append(industry.strip())
                if board.strip() and board.strip().upper() != "ALL":
                    where.append("board = ?")
                    params.append(board.strip().upper())
                row = cur.execute(f"SELECT COUNT(*) FROM stocks WHERE {' AND '.join(where)}", params).fetchone()
                return int(row[0]) if row else 0
            finally:
                cur.close()

        return await asyncio.to_thread(_run)

    @staticmethod
    def _rows_to_daily_bars(rows: list[tuple[Any, ...]], adjust: str) -> list[DailyBar]:
        if not rows:
            return []
        latest_factor = rows[-1][11] or 1.0
        result: list[DailyBar] = []
        for r in rows:
            f = (r[11] or 1.0) / latest_factor if adjust == "qfq" and latest_factor else 1.0
            result.append(
                DailyBar(
                    ts_code=r[0],
                    trade_date=r[1],
                    open=round(r[2] * f, 2),
                    high=round(r[3] * f, 2),
                    low=round(r[4] * f, 2),
                    close=round(r[5] * f, 2),
                    pre_close=round(r[6] * f, 2),
                    change_pct=r[7],
                    volume=r[8],
                    amount=r[9],
                    turnover_rate=r[10],
                    adj_factor=r[11] or 1.0,
                )
            )
        return result

    async def query_daily_bars(
        self,
        ts_code: str,
        *,
        start_date: Optional[date] = None,
        end_date: Optional[date] = None,
        adjust: Literal["none", "qfq"] = "qfq",
        limit: int = 250,
    ) -> list[DailyBar]:
        canon = normalize_ts_code(ts_code)

        def _run() -> list[DailyBar]:
            cur = self._conn.cursor()
            try:
                where = ["ts_code = ?"]
                params: list[Any] = [canon]
                if start_date:
                    where.append("trade_date >= ?")
                    params.append(start_date)
                if end_date:
                    where.append("trade_date <= ?")
                    params.append(end_date)
                sql = (
                    "SELECT ts_code, trade_date, open, high, low, close, pre_close, change_pct, "
                    "volume, amount, turnover_rate, adj_factor "
                    f"FROM daily_bars WHERE {' AND '.join(where)} ORDER BY trade_date DESC LIMIT ?"
                )
                params.append(limit)
                rows = list(reversed(cur.execute(sql, params).fetchall()))
                return self._rows_to_daily_bars(rows, adjust)
            finally:
                cur.close()

        return await asyncio.to_thread(_run)

    async def query_daily_bars_batch(
        self,
        ts_codes: list[str],
        *,
        adjust: Literal["none", "qfq"] = "qfq",
        limit_per_stock: int = 65,
    ) -> dict[str, list[DailyBar]]:
        codes = list(dict.fromkeys(normalize_ts_code(c) for c in ts_codes if str(c).strip()))
        if not codes:
            return {}
        cap = max(1, int(limit_per_stock))

        def _run() -> dict[str, list[DailyBar]]:
            cur = self._conn.cursor()
            try:
                placeholders = ",".join("?" for _ in codes)
                sql = (
                    "SELECT ts_code, trade_date, open, high, low, close, pre_close, change_pct, "
                    "volume, amount, turnover_rate, adj_factor "
                    "FROM ("
                    "    SELECT ts_code, trade_date, open, high, low, close, pre_close, change_pct, "
                    "           volume, amount, turnover_rate, adj_factor, "
                    "           ROW_NUMBER() OVER (PARTITION BY ts_code ORDER BY trade_date DESC) AS rn "
                    f"    FROM daily_bars WHERE ts_code IN ({placeholders})"
                    ") t "
                    "WHERE rn <= ? "
                    "ORDER BY ts_code ASC, trade_date ASC"
                )
                rows = cur.execute(sql, [*codes, cap]).fetchall()
                grouped: dict[str, list[tuple[Any, ...]]] = {c: [] for c in codes}
                for r in rows:
                    grouped.setdefault(str(r[0]), []).append(r)
                return {c: self._rows_to_daily_bars(grouped.get(c, []), adjust) for c in codes}
            finally:
                cur.close()

        return await asyncio.to_thread(_run)

    async def query_market_rps_frame(
        self,
        *,
        end_date: Optional[date] = None,
    ) -> tuple[Optional[date], list[dict[str, Any]]]:
        def _run() -> tuple[Optional[date], list[dict[str, Any]]]:
            cur = self._conn.cursor()
            try:
                where_clause = "WHERE b.trade_date <= ?" if end_date is not None else ""
                params: list[Any] = [end_date] if end_date is not None else []
                sql = f"""
                    WITH base_bars AS (
                        SELECT
                            b.ts_code,
                            b.trade_date,
                            b.high,
                            b.low,
                            b.close,
                            b.amount,
                            COALESCE(NULLIF(b.adj_factor, 0), 1.0) AS adj,
                            ROW_NUMBER() OVER (PARTITION BY b.ts_code ORDER BY b.trade_date DESC) AS rn,
                            FIRST_VALUE(COALESCE(NULLIF(b.adj_factor, 0), 1.0)) OVER (
                                PARTITION BY b.ts_code ORDER BY b.trade_date DESC
                            ) AS latest_adj,
                            COUNT(*) OVER (PARTITION BY b.ts_code) AS total_bars
                        FROM daily_bars b
                        {where_clause}
                    ),
                    qfq_bars AS (
                        SELECT
                            ts_code,
                            trade_date,
                            rn,
                            total_bars,
                            close * adj / latest_adj AS qfq_close,
                            high * adj / latest_adj AS qfq_high,
                            low * adj / latest_adj AS qfq_low,
                            amount
                        FROM base_bars
                        WHERE rn <= 250
                    ),
                    agg AS (
                        SELECT
                            ts_code,
                            MAX(CASE WHEN rn = 1 THEN trade_date END) AS latest_trade_date,
                            MAX(CASE WHEN rn = 1 THEN qfq_close END) AS latest_close,
                            AVG(CASE WHEN rn <= 20 THEN amount END) AS avg_amount_20d,
                            MAX(CASE WHEN rn = 21 THEN qfq_close END) AS close_20d_ago,
                            MAX(CASE WHEN rn = 61 THEN qfq_close END) AS close_60d_ago,
                            MAX(CASE WHEN rn = 121 THEN qfq_close END) AS close_120d_ago,
                            CASE WHEN COUNT(CASE WHEN rn <= 50 THEN 1 END) = 50
                                 THEN AVG(CASE WHEN rn <= 50 THEN qfq_close END) END AS ma50,
                            CASE WHEN COUNT(CASE WHEN rn <= 150 THEN 1 END) = 150
                                 THEN AVG(CASE WHEN rn <= 150 THEN qfq_close END) END AS ma150,
                            CASE WHEN COUNT(CASE WHEN rn <= 200 THEN 1 END) = 200
                                 THEN AVG(CASE WHEN rn <= 200 THEN qfq_close END) END AS ma200,
                            CASE WHEN COUNT(CASE WHEN rn BETWEEN 21 AND 220 THEN 1 END) = 200
                                 THEN AVG(CASE WHEN rn BETWEEN 21 AND 220 THEN qfq_close END) END AS ma200_20d_ago,
                            MAX(qfq_high) AS high_250d,
                            MIN(qfq_low) AS low_250d,
                            MAX(total_bars) AS bars_count
                        FROM qfq_bars
                        GROUP BY ts_code
                    )
                    SELECT
                        a.ts_code,
                        COALESCE(s.name, a.ts_code) AS name,
                        COALESCE(s.industry, '') AS industry,
                        COALESCE(s.is_st, FALSE) AS is_st,
                        a.latest_trade_date,
                        ROUND(a.latest_close, 4) AS latest_close,
                        a.avg_amount_20d,
                        CASE WHEN a.latest_close > 0 AND a.close_20d_ago > 0
                             THEN ROUND((a.latest_close / a.close_20d_ago - 1.0) * 100.0, 2) END AS ret_20d,
                        CASE WHEN a.latest_close > 0 AND a.close_60d_ago > 0
                             THEN ROUND((a.latest_close / a.close_60d_ago - 1.0) * 100.0, 2) END AS ret_60d,
                        CASE WHEN a.latest_close > 0 AND a.close_120d_ago > 0
                             THEN ROUND((a.latest_close / a.close_120d_ago - 1.0) * 100.0, 2) END AS ret_120d,
                        ROUND(a.ma50, 3) AS ma50,
                        ROUND(a.ma150, 3) AS ma150,
                        ROUND(a.ma200, 3) AS ma200,
                        ROUND(a.ma200_20d_ago, 3) AS ma200_20d_ago,
                        ROUND(a.high_250d, 3) AS high_250d,
                        ROUND(a.low_250d, 3) AS low_250d,
                        a.bars_count
                    FROM agg a
                    LEFT JOIN stocks s ON s.ts_code = a.ts_code
                    WHERE COALESCE(s.status, 'LISTED') = 'LISTED'
                    ORDER BY a.ts_code
                """
                rows = cur.execute(sql, params).fetchall()
                if not rows:
                    return None, []

                def _clean_num(val: Any) -> float | None:
                    if val is None:
                        return None
                    num = float(val)
                    return num if math.isfinite(num) else None

                as_of_date: Optional[date] = None
                frame_rows: list[dict[str, Any]] = []
                for r in rows:
                    td = r[4]
                    if td is not None and (as_of_date is None or td > as_of_date):
                        as_of_date = td
                    frame_rows.append(
                        {
                            "ts_code": str(r[0]),
                            "name": str(r[1] or r[0]),
                            "industry": str(r[2] or ""),
                            "is_st": bool(r[3]),
                            "latest_close": _clean_num(r[5]),
                            "avg_amount_20d": _clean_num(r[6]),
                            "ret_20d": _clean_num(r[7]),
                            "ret_60d": _clean_num(r[8]),
                            "ret_120d": _clean_num(r[9]),
                            "ma50": _clean_num(r[10]),
                            "ma150": _clean_num(r[11]),
                            "ma200": _clean_num(r[12]),
                            "ma200_20d_ago": _clean_num(r[13]),
                            "high_250d": _clean_num(r[14]),
                            "low_250d": _clean_num(r[15]),
                            "bars_count": int(r[16] or 0),
                        }
                    )
                return as_of_date, frame_rows
            finally:
                cur.close()

        return await asyncio.to_thread(_run)

    @staticmethod
    def _calc_percentile(latest_val: float | None, values: list[float]) -> float | None:
        if latest_val is None or not math.isfinite(latest_val) or latest_val <= 0 or not values:
            return None
        n = len(values)
        if n == 1:
            return 50.0
        less = sum(1 for v in values if v < latest_val)
        eq = sum(1 for v in values if v == latest_val)
        pct = ((less + 0.5 * max(0, eq - 1)) / (n - 1)) * 100.0
        return round(max(0.0, min(100.0, pct)), 1)

    async def query_valuation_percentiles(self, ts_code: str) -> dict[str, Any]:
        canon = normalize_ts_code(ts_code)

        def _run() -> dict[str, Any]:
            cur = self._conn.cursor()
            try:
                rows = cur.execute(
                    "SELECT trade_date, pe_ttm, pb, total_mv, circ_mv "
                    "FROM daily_valuation_snapshots WHERE ts_code = ? ORDER BY trade_date ASC",
                    [canon],
                ).fetchall()
                if not rows:
                    return {
                        "ts_code": canon,
                        "has_data": False,
                        "latest_trade_date": None,
                        "sample_count_all": 0,
                        "sample_count_1y": 0,
                        "pe_sample_count_all": 0,
                        "pe_sample_count_1y": 0,
                        "pb_sample_count_all": 0,
                        "pb_sample_count_1y": 0,
                        "latest_pe_ttm": None,
                        "latest_pb": None,
                        "latest_total_mv": None,
                        "latest_circ_mv": None,
                        "pe_pct_1y": None,
                        "pe_pct_all": None,
                        "pb_pct_1y": None,
                        "pb_pct_all": None,
                    }

                latest_date: date = rows[-1][0]
                cutoff_1y = latest_date - timedelta(days=365)

                def _pos_float(val: Any) -> float | None:
                    if val is None:
                        return None
                    num = float(val)
                    return num if math.isfinite(num) and num > 0 else None

                def _any_float(val: Any) -> float | None:
                    if val is None:
                        return None
                    num = float(val)
                    return num if math.isfinite(num) else None

                latest_pe = _any_float(rows[-1][1])
                latest_pb = _any_float(rows[-1][2])
                latest_tmv = _any_float(rows[-1][3])
                latest_cmv = _any_float(rows[-1][4])

                rows_1y = [r for r in rows if r[0] >= cutoff_1y]
                pe_all = [v for r in rows if (v := _pos_float(r[1])) is not None]
                pe_1y = [v for r in rows_1y if (v := _pos_float(r[1])) is not None]
                pb_all = [v for r in rows if (v := _pos_float(r[2])) is not None]
                pb_1y = [v for r in rows_1y if (v := _pos_float(r[2])) is not None]

                return {
                    "ts_code": canon,
                    "has_data": True,
                    "latest_trade_date": latest_date.isoformat(),
                    "sample_count_all": len(rows),
                    "sample_count_1y": len(rows_1y),
                    "pe_sample_count_all": len(pe_all),
                    "pe_sample_count_1y": len(pe_1y),
                    "pb_sample_count_all": len(pb_all),
                    "pb_sample_count_1y": len(pb_1y),
                    "latest_pe_ttm": latest_pe,
                    "latest_pb": latest_pb,
                    "latest_total_mv": latest_tmv,
                    "latest_circ_mv": latest_cmv,
                    "pe_pct_1y": self._calc_percentile(latest_pe, pe_1y),
                    "pe_pct_all": self._calc_percentile(latest_pe, pe_all),
                    "pb_pct_1y": self._calc_percentile(latest_pb, pb_1y),
                    "pb_pct_all": self._calc_percentile(latest_pb, pb_all),
                }
            finally:
                cur.close()

        return await asyncio.to_thread(_run)

    async def update_stock_sector_metadata(self, updates: list[tuple[str, str, list[str]]]) -> int:
        if not updates:
            return 0
        merged_inputs: dict[str, tuple[str, list[str]]] = {}
        for raw_code, raw_industry, raw_concepts in updates:
            if not str(raw_code).strip():
                continue
            canon = normalize_ts_code(raw_code)
            ind = str(raw_industry or "").strip()
            concepts = [str(c).strip() for c in (raw_concepts or []) if str(c).strip()]
            prev_ind, prev_concepts = merged_inputs.get(canon, ("", []))
            combined_concepts = list(dict.fromkeys(prev_concepts + concepts))
            merged_inputs[canon] = (ind or prev_ind, combined_concepts)

        if not merged_inputs:
            return 0

        def _write() -> int:
            cur = self._conn.cursor()
            updated = 0
            try:
                cur.execute("BEGIN TRANSACTION")
                for canon, (new_ind, new_concepts) in merged_inputs.items():
                    if not new_ind and not new_concepts:
                        continue
                    row = cur.execute(
                        "SELECT industry, concepts_json FROM stocks WHERE ts_code = ?",
                        [canon],
                    ).fetchone()
                    if not row:
                        continue
                    cur_ind = str(row[0] or "").strip()
                    cur_concepts = [str(c).strip() for c in json.loads(row[1] or "[]") if str(c).strip()]
                    final_ind = new_ind if new_ind else cur_ind
                    final_concepts = list(dict.fromkeys(cur_concepts + new_concepts))
                    cur.execute(
                        "UPDATE stocks SET industry = ?, concepts_json = ? WHERE ts_code = ?",
                        [final_ind, json.dumps(final_concepts, ensure_ascii=False), canon],
                    )
                    updated += 1
                cur.execute("COMMIT")
                return updated
            except Exception:
                try:
                    cur.execute("ROLLBACK")
                except Exception:
                    pass
                raise
            finally:
                cur.close()

        async with self._write_lock:
            return await asyncio.to_thread(_write)

    def _verified_history_dates(
        self, cur: duckdb.DuckDBPyConnection, table: str, where: str, params: list[Any],
    ) -> list[date]:
        dates = cur.execute(f"SELECT DISTINCT trade_date FROM {table} WHERE {where} ORDER BY trade_date", params)
        return [row[0] for row in dates.fetchall() if self.calendar.is_trading_day(row[0])]

    def _market_history_filter(self, cur: duckdb.DuckDBPyConnection, table: str, where: str) -> str:
        trusted = f"({where}) AND date_basis IN ('upstream', 'verified_request')"
        days = self._verified_history_dates(cur, table, trusted, [])
        if not days:
            return "FALSE"
        date_literals = ", ".join(f"DATE '{day.isoformat()}'" for day in days)
        return f"{trusted} AND trade_date IN ({date_literals})"

    async def query_sector_snapshot(
        self, sector_type: str, end_date: date,
    ) -> tuple[list[SectorQuote], str | None]:
        def _run() -> tuple[list[SectorQuote], str | None]:
            cur = self._conn.cursor()
            try:
                where = "sector_type = ? AND trade_date <= ? AND date_basis IN ('upstream', 'verified_request')"
                dates = self._verified_history_dates(cur, "sector_quotes", where, [sector_type, end_date])
                if not dates:
                    return [], None
                records = cur.execute(
                    f"SELECT * FROM sector_quotes WHERE {where} AND trade_date = ? "
                    "ORDER BY change_pct DESC, sector_code",
                    [sector_type, end_date, dates[-1]],
                )
                names = [item[0] for item in records.description]
                result: list[SectorQuote] = []
                sources = set()
                for values in records.fetchall():
                    row = dict(zip(names, values, strict=True))
                    row["constituents"] = json.loads(row.pop("constituents_json") or "[]")
                    if source := row.pop("source"):
                        sources.add(source)
                    result.append(SectorQuote.model_validate(row))
                return result, "+".join(sorted(sources)) or None
            finally:
                cur.close()

        return await asyncio.to_thread(_run)

    @staticmethod
    def _row_to_limit_up_item(names: list[str], values: tuple[Any, ...]) -> tuple[LimitUpItem, Optional[str]]:
        row = dict(zip(names, values, strict=True))
        row["reason_tags"] = json.loads(row.pop("reason_tags_json") or "[]")
        source = row.pop("source", None)
        return LimitUpItem.model_validate(row), source

    async def query_limit_up_snapshot(
        self, end_date: date,
    ) -> tuple[list[LimitUpItem], str | None]:
        def _run() -> tuple[list[LimitUpItem], str | None]:
            cur = self._conn.cursor()
            try:
                where = "trade_date <= ? AND date_basis IN ('upstream', 'verified_request')"
                dates = self._verified_history_dates(cur, "limit_up_items", where, [end_date])
                if not dates:
                    return [], None
                records = cur.execute(
                    f"SELECT * FROM limit_up_items WHERE {where} AND trade_date = ?", [end_date, dates[-1]],
                )
                names = [item[0] for item in records.description]
                result: list[LimitUpItem] = []
                sources = set()
                for values in records.fetchall():
                    item, source = self._row_to_limit_up_item(names, values)
                    if source:
                        sources.add(source)
                    result.append(item)
                return result, "+".join(sorted(sources)) or None
            finally:
                cur.close()

        return await asyncio.to_thread(_run)

    async def query_limit_up_history(
        self,
        days: int = 10,
        *,
        end_date: Optional[date] = None,
    ) -> tuple[dict[date, list[LimitUpItem]], dict[tuple[str, date], float]]:
        """Load the latest ``days`` verified limit-up dates and next-trading-day returns for prior SEALED stocks."""
        cap = max(1, int(days))

        def _run() -> tuple[dict[date, list[LimitUpItem]], dict[tuple[str, date], float]]:
            cur = self._conn.cursor()
            try:
                if end_date is not None:
                    where = "trade_date <= ? AND date_basis IN ('upstream', 'verified_request')"
                    params: list[Any] = [end_date]
                else:
                    where = "date_basis IN ('upstream', 'verified_request')"
                    params = []
                dates = self._verified_history_dates(cur, "limit_up_items", where, params)
                if not dates:
                    return {}, {}
                target_dates = dates[-cap:]
                placeholders = ",".join("?" for _ in target_dates)
                records = cur.execute(
                    "SELECT * FROM limit_up_items "
                    f"WHERE date_basis IN ('upstream', 'verified_request') AND trade_date IN ({placeholders}) "
                    "ORDER BY trade_date ASC, consecutive_days DESC, change_pct DESC",
                    list(target_dates),
                )
                names = [item[0] for item in records.description]
                by_date: dict[date, list[LimitUpItem]] = {d: [] for d in target_dates}
                for values in records.fetchall():
                    item, _ = self._row_to_limit_up_item(names, values)
                    if item.trade_date is not None:
                        by_date.setdefault(item.trade_date, []).append(item)

                end_filter = "AND b.trade_date <= ?" if end_date is not None else ""
                ret_params: list[Any] = list(target_dates)
                if end_date is not None:
                    ret_params.append(end_date)

                ret_rows = cur.execute(
                    f"""
                    WITH target_sealed AS (
                        SELECT DISTINCT ts_code, trade_date
                        FROM limit_up_items
                        WHERE date_basis IN ('upstream', 'verified_request')
                          AND status = 'SEALED'
                          AND trade_date IN ({placeholders})
                    ),
                    next_bar_dates AS (
                        SELECT t.ts_code, t.trade_date AS lim_date, MIN(b.trade_date) AS next_date
                        FROM target_sealed t
                        JOIN daily_bars b
                          ON b.ts_code = t.ts_code
                         AND b.trade_date > t.trade_date
                         AND b.trade_date <= t.trade_date + 14
                         {end_filter}
                        GROUP BY t.ts_code, t.trade_date
                    )
                    SELECT n.ts_code, n.lim_date, b.change_pct
                    FROM next_bar_dates n
                    JOIN daily_bars b
                      ON b.ts_code = n.ts_code AND b.trade_date = n.next_date
                    """,
                    ret_params,
                ).fetchall()
                next_day_returns: dict[tuple[str, date], float] = {}
                for code, lim_date, chg in ret_rows:
                    if chg is not None and math.isfinite(float(chg)):
                        next_day_returns[(str(code), lim_date)] = float(chg)
                return by_date, next_day_returns
            finally:
                cur.close()

        return await asyncio.to_thread(_run)

    async def query_sector_rotation(
        self, sector_type: str = "CONCEPT", days: int = 5, *, end_date: date | None = None,
    ) -> list[dict[str, Any]]:
        def _run() -> list[dict[str, Any]]:
            cur = self._conn.cursor()
            try:
                where = "sector_type = ? AND trade_date <= ? AND date_basis IN ('upstream', 'verified_request')"
                end = end_date or self.calendar.market_data_day(datetime.now(SHANGHAI_TZ))
                known = self._verified_history_dates(cur, "sector_quotes", where, [sector_type, end])
                if not known:
                    return []
                window = [known[-1]]
                while len(window) < days:
                    window.append(self.calendar.previous_trading_day(window[-1]))
                window.reverse()
                dates = sorted(set(window) & set(known))
                placeholders = ",".join("?" for _ in dates)
                rows = cur.execute(
                    f"SELECT sector_code, name, trade_date, change_pct, net_inflow FROM sector_quotes "
                    f"WHERE {where} AND trade_date IN ({placeholders}) ORDER BY trade_date",
                    [sector_type, end, *dates],
                ).fetchall()
                grouped: dict[str, dict[str, Any]] = {}
                for code, name, td, pct, flow in rows:
                    clean_name = str(name or code).strip()
                    key = clean_name
                    entry = grouped.setdefault(
                        key,
                        {"sector_code": code, "name": clean_name, "daily": {}, "cumulative_pct": None, "latest_flow": None},
                    )
                    # Prefer rows that carry flow or non-legacy codes when same sector name exists across providers
                    if td.isoformat() not in entry["daily"] or (flow is not None and entry["latest_flow"] is None):
                        entry["daily"][td.isoformat()] = pct
                    if td == dates[-1]:
                        entry["name"] = clean_name
                        if flow is not None:
                            entry["latest_flow"] = flow
                for entry in grouped.values():
                    if len(entry["daily"]) == days:
                        entry["cumulative_pct"] = round((prod(1 + pct / 100 for pct in entry["daily"].values()) - 1) * 100, 2)
                items = sorted(
                    grouped.values(),
                    key=lambda row: (
                        row["cumulative_pct"] is None,
                        -(row["cumulative_pct"] if row["cumulative_pct"] is not None
                          else row["daily"].get(dates[-1].isoformat(), float("-inf"))),
                        row["sector_code"],
                    ),
                )
                return [{
                    "dates": [d.isoformat() for d in dates],
                    "missing_dates": [d.isoformat() for d in window if d not in dates],
                    "requested_days": days,
                    "sectors": items,
                }]
            finally:
                cur.close()

        return await asyncio.to_thread(_run)

    async def query_sector_fund_flow_snapshot(self, end_date: date) -> tuple[list[dict[str, Any]], date | None, str]:
        def _run() -> tuple[list[dict[str, Any]], date | None, str]:
            cur = self._conn.cursor()
            try:
                where = "target_type = 'SECTOR' AND trade_date <= ? AND date_basis IN ('upstream', 'verified_request')"
                days = self._verified_history_dates(cur, "fund_flows", where, [end_date])
                if not days:
                    return [], None, "duckdb"
                rows = cur.execute(
                    "SELECT target_code, target_name, main_net_inflow, source FROM fund_flows "
                    f"WHERE {where} AND trade_date = ? ORDER BY abs(main_net_inflow) DESC, target_code",
                    [end_date, days[-1]],
                ).fetchall()
                source = "+".join(sorted({row[3] for row in rows if row[3]}))
                return [
                    {"code": code, "name": name, "net_inflow": net} for code, name, net, _ in rows
                ], days[-1], f"archive:{source}" if source else "duckdb"
            finally:
                cur.close()

        return await asyncio.to_thread(_run)

    async def query_latest_financial(self, ts_code: str, *, as_of: date | None = None) -> Optional[StockFinancialReport]:
        canon = normalize_ts_code(ts_code)

        def _run() -> Optional[StockFinancialReport]:
            cur = self._conn.cursor()
            try:
                cutoff = "" if as_of is None else " AND announcement_date <= ?"
                args = [canon] if as_of is None else [canon, as_of]
                r = cur.execute(
                    "SELECT ts_code, report_period, revenue, revenue_yoy, net_profit, net_profit_yoy, "
                    "deducted_net_profit, gross_margin, net_margin, roe, ocf_to_net_profit, debt_ratio, "
                    "guidance_summary, quarters_json, segments_json, announcement_date "
                    f"FROM financial_reports WHERE ts_code = ?{cutoff} ORDER BY report_period DESC LIMIT 1",
                    args,
                ).fetchone()
                if not r:
                    return None
                return StockFinancialReport(
                    ts_code=r[0],
                    report_period=r[1],
                    revenue=r[2],
                    revenue_yoy=r[3],
                    net_profit=r[4],
                    net_profit_yoy=r[5],
                    deducted_net_profit=r[6],
                    gross_margin=r[7],
                    net_margin=r[8],
                    roe=r[9],
                    ocf_to_net_profit=r[10],
                    debt_ratio=r[11],
                    guidance_summary=r[12],
                    quarters=[QuarterlyFinancial(**q) for q in json.loads(r[13] or "[]")] if as_of is None else [],
                    revenue_segments=[RevenueSegment(**s) for s in json.loads(r[14] or "[]")],
                    announcement_date=r[15],
                )
            finally:
                cur.close()

        return await asyncio.to_thread(_run)

    async def query_news(
        self,
        *,
        ts_code: Optional[str] = None,
        news_type: Optional[str] = None,
        limit: int = 30,
    ) -> list[NewsItem]:
        canon = normalize_ts_code(ts_code) if ts_code else None

        def _run() -> list[NewsItem]:
            cur = self._conn.cursor()
            try:
                where = ["1=1"]
                params: list[Any] = []
                if canon:
                    where.append("related_codes_json LIKE ?")
                    params.append(f"%{canon}%")
                if news_type and news_type != "ALL":
                    where.append("news_type = ?")
                    params.append(news_type)
                sql = (
                    "SELECT news_id, news_type, source, published_at, title, content, "
                    "related_codes_json, related_sectors_json, sentiment_hint "
                    f"FROM news_items WHERE {' AND '.join(where)} ORDER BY published_at DESC LIMIT ?"
                )
                params.append(limit)
                rows = cur.execute(sql, params).fetchall()
                return [
                    NewsItem(
                        news_id=r[0],
                        news_type=r[1],
                        source=r[2],
                        published_at=r[3].replace(tzinfo=SHANGHAI_TZ) if isinstance(r[3], datetime) and r[3].tzinfo is None else r[3],
                        title=r[4],
                        content=r[5] or "",
                        related_codes=json.loads(r[6] or "[]"),
                        related_sectors=json.loads(r[7] or "[]"),
                        sentiment_hint=r[8],
                    )
                    for r in rows
                ]
            finally:
                cur.close()

        return await asyncio.to_thread(_run)

    async def query_dragon_tiger_by_date(self, trade_date: Optional[date] = None) -> list[DragonTigerRecord]:
        def _run() -> list[DragonTigerRecord]:
            cur = self._conn.cursor()
            try:
                td = trade_date
                if td is None:
                    row = cur.execute("SELECT MAX(trade_date) FROM dragon_tiger_records").fetchone()
                    if not row or row[0] is None:
                        return []
                    td = row[0]
                rows = cur.execute(
                    """
                    SELECT ts_code, trade_date, name, close, change_pct, reason,
                           buy_total, sell_total, net_buy, inst_net_buy, seats_json
                    FROM dragon_tiger_records
                    WHERE trade_date = ?
                    ORDER BY net_buy DESC
                    """,
                    [td],
                ).fetchall()
                return [self._row_to_lhb(r) for r in rows]
            finally:
                cur.close()

        return await asyncio.to_thread(_run)

    async def query_stock_dragon_tiger(self, ts_code: str, *, since_date: date, limit: int = 30) -> list[DragonTigerRecord]:
        canon = normalize_ts_code(ts_code)

        def _run() -> list[DragonTigerRecord]:
            cur = self._conn.cursor()
            try:
                rows = cur.execute(
                    """
                    SELECT ts_code, trade_date, name, close, change_pct, reason,
                           buy_total, sell_total, net_buy, inst_net_buy, seats_json
                    FROM dragon_tiger_records
                    WHERE ts_code = ? AND trade_date >= ?
                    ORDER BY trade_date DESC
                    LIMIT ?
                    """,
                    [canon, since_date, limit],
                ).fetchall()
                return [self._row_to_lhb(r) for r in rows]
            finally:
                cur.close()

        return await asyncio.to_thread(_run)

    async def query_recent_dragon_tiger(self, *, since_date: date, limit: int = 500) -> list[DragonTigerRecord]:
        def _run() -> list[DragonTigerRecord]:
            cur = self._conn.cursor()
            try:
                rows = cur.execute(
                    """
                    SELECT ts_code, trade_date, name, close, change_pct, reason,
                           buy_total, sell_total, net_buy, inst_net_buy, seats_json
                    FROM dragon_tiger_records
                    WHERE trade_date >= ?
                    ORDER BY trade_date DESC, net_buy DESC
                    LIMIT ?
                    """,
                    [since_date, limit],
                ).fetchall()
                return [self._row_to_lhb(r) for r in rows]
            finally:
                cur.close()

        return await asyncio.to_thread(_run)

    async def query_future_closes(self, ts_code: str, after_date: date, limit: int = 5) -> list[float]:
        canon = normalize_ts_code(ts_code)

        def _run() -> list[float]:
            cur = self._conn.cursor()
            try:
                rows = cur.execute(
                    """
                    SELECT close FROM daily_bars
                    WHERE ts_code = ? AND trade_date > ?
                    ORDER BY trade_date ASC
                    LIMIT ?
                    """,
                    [canon, after_date, limit],
                ).fetchall()
                return [float(r[0]) for r in rows if r[0] is not None]
            finally:
                cur.close()

        return await asyncio.to_thread(_run)

    @staticmethod
    def _row_to_lhb(r: tuple[Any, ...]) -> DragonTigerRecord:
        seats_raw = json.loads(r[10] or "[]")
        return DragonTigerRecord(
            ts_code=r[0],
            trade_date=r[1],
            name=r[2],
            close=float(r[3] or 0),
            change_pct=float(r[4]) if r[4] is not None else None,
            reason=r[5] or "",
            buy_total=float(r[6]) if r[6] is not None else None,
            sell_total=float(r[7]) if r[7] is not None else None,
            net_buy=float(r[8]) if r[8] is not None else None,
            inst_net_buy=float(r[9]) if r[9] is not None else None,
            seats=[DragonTigerSeat(**s) for s in seats_raw],
        )

    async def get_coverage_stats(self) -> dict[str, Any]:
        def _run() -> dict[str, Any]:
            cur = self._conn.cursor()
            try:
                stocks_cnt = cur.execute("SELECT COUNT(*) FROM stocks").fetchone()[0]
                bars_row = cur.execute("SELECT COUNT(*), MIN(trade_date), MAX(trade_date) FROM daily_bars").fetchone()
                bars_stocks_cnt = int(cur.execute("SELECT COUNT(DISTINCT ts_code) FROM daily_bars").fetchone()[0] or 0)
                min_full_threshold = max(2, min(500, math.ceil(bars_stocks_cnt * 0.5))) if bars_stocks_cnt >= 2 else 1
                full_market_row = cur.execute(
                    """
                    SELECT trade_date, COUNT(DISTINCT ts_code) AS stock_cnt
                    FROM daily_bars
                    GROUP BY trade_date
                    HAVING COUNT(DISTINCT ts_code) >= ?
                    ORDER BY trade_date DESC
                    LIMIT 1
                    """,
                    [min_full_threshold],
                ).fetchone()
                def _trusted_coverage(table: str) -> tuple[Any, ...]:
                    predicate = self._market_history_filter(cur, table, "TRUE")
                    return cur.execute(
                        f"SELECT COUNT(*), MIN(trade_date), MAX(trade_date) FROM {table} WHERE {predicate}"
                    ).fetchone()

                reports_row = cur.execute(
                    "SELECT COUNT(*), MIN(TRY_CAST(report_period AS DATE)), MAX(TRY_CAST(report_period AS DATE)) FROM financial_reports"
                ).fetchone()
                sec_row = _trusted_coverage("sector_quotes")
                val_row = cur.execute(
                    "SELECT COUNT(*), MIN(trade_date), MAX(trade_date) FROM daily_valuation_snapshots"
                ).fetchone()
                lhb_row = cur.execute(
                    "SELECT COUNT(*), MIN(trade_date), MAX(trade_date) FROM dragon_tiger_records"
                ).fetchone()
                flow_row = _trusted_coverage("fund_flows")
                lim_row = _trusted_coverage("limit_up_items")
                news_cnt = cur.execute("SELECT COUNT(*) FROM news_items").fetchone()[0]

                def _fmt(row: tuple[Any, ...]) -> dict[str, Any]:
                    return {
                        "rows": int(row[0] or 0),
                        "min_date": row[1].isoformat() if row[1] else None,
                        "max_date": row[2].isoformat() if row[2] else None,
                    }

                daily_bars_fmt = _fmt(bars_row)
                daily_bars_fmt["covered_stocks"] = bars_stocks_cnt
                daily_bars_fmt["full_market_max_date"] = (
                    full_market_row[0].isoformat() if full_market_row and full_market_row[0] else daily_bars_fmt["max_date"]
                )
                daily_bars_fmt["full_market_stock_count"] = int(full_market_row[1]) if full_market_row else 0
                latest_day_stock_count = 0
                if bars_row and bars_row[2] is not None:
                    latest_day_stock_count = int(
                        cur.execute(
                            """
                            SELECT COUNT(DISTINCT b.ts_code)
                            FROM daily_bars b
                            JOIN stocks s ON s.ts_code = b.ts_code
                            WHERE b.trade_date = ? AND s.status = 'LISTED'
                            """,
                            [bars_row[2]],
                        ).fetchone()[0]
                        or 0
                    )
                listed_cnt = int(
                    cur.execute("SELECT COUNT(*) FROM stocks WHERE status = 'LISTED'").fetchone()[0] or stocks_cnt
                )
                daily_bars_fmt["latest_date_stock_count"] = latest_day_stock_count
                daily_bars_fmt["lagging_stocks"] = max(0, listed_cnt - latest_day_stock_count) if listed_cnt else 0

                return {
                    "stocks_count": int(stocks_cnt),
                    "daily_bars": daily_bars_fmt,
                    "sector_quotes": _fmt(sec_row),
                    "financial_reports": _fmt(reports_row),
                    "daily_valuation_snapshots": _fmt(val_row),
                    "dragon_tiger_records": _fmt(lhb_row),
                    "fund_flows": _fmt(flow_row),
                    "limit_up_items": _fmt(lim_row),
                    "news_count": int(news_cnt),
                }
            finally:
                cur.close()

        return await asyncio.to_thread(_run)

    async def export_quant_slice(
        self,
        slice_dir: Path,
        *,
        end_date: date,
        start_date: Optional[date] = None,
        tables: Sequence[str] = ("stocks", "daily_bars"),
    ) -> dict[str, str]:
        """Export read-only Parquet slices filtered strictly to <= end_date for isolated subprocess execution."""
        dated_tables = {
            "daily_bars",
            "daily_valuation_snapshots",
            "dragon_tiger_records",
            "fund_flows",
            "limit_up_items",
            "sector_quotes",
        }
        static_tables = {"stocks", "financial_reports"}
        allowed = dated_tables | static_tables

        def _run() -> dict[str, str]:
            slice_dir.mkdir(parents=True, exist_ok=True)
            cur = self._conn.cursor()
            exported: dict[str, str] = {}
            try:
                for tbl in tables:
                    if tbl not in allowed:
                        raise ValueError(f"Unsupported slice table: {tbl}")
                    out_path = (slice_dir / f"{tbl}.parquet").resolve()
                    out_sql = out_path.as_posix().replace("'", "''")
                    if tbl in dated_tables:
                        predicate = f"trade_date <= DATE '{end_date.isoformat()}'"
                        if start_date is not None:
                            predicate += f" AND trade_date >= DATE '{start_date.isoformat()}'"
                        if tbl in _MARKET_HISTORY_TABLES:
                            predicate = self._market_history_filter(cur, tbl, predicate)
                        query = f"SELECT * FROM {tbl} WHERE {predicate}"
                    else:
                        query = f"SELECT * FROM {tbl}"
                    cur.execute(f"COPY ({query}) TO '{out_sql}' (FORMAT PARQUET)")
                    exported[tbl] = str(out_path)
                return exported
            finally:
                cur.close()

        return await asyncio.to_thread(_run)

    @staticmethod
    def _row_to_stock(r: tuple[Any, ...]) -> Stock:
        return Stock(
            ts_code=r[0],
            symbol=r[1],
            name=r[2],
            exchange=r[3],
            board=r[4],
            industry=r[5] or "",
            concepts=json.loads(r[6] or "[]"),
            list_date=r[7],
            is_st=bool(r[8]),
            status=r[9] or "LISTED",
            total_mv=r[10],
            circ_mv=r[11],
            pe_ttm=r[12],
            pb=r[13],
        )

    # ---------- TimeMachine Read-Only Query Helpers ----------
    @staticmethod
    def _parse_concepts_json(raw: Any) -> list[str]:
        if not raw:
            return []
        try:
            loaded = json.loads(str(raw))
        except Exception:
            return []
        if not isinstance(loaded, list):
            return []
        return [str(c).strip() for c in loaded if str(c).strip()]

    @staticmethod
    def _parse_optional_date(val: Any) -> Optional[date]:
        if val is None:
            return None
        if isinstance(val, datetime):
            return val.date()
        if isinstance(val, date):
            return val
        text = str(val).strip()
        if not text:
            return None
        if m := re.match(r"^(\d{4})[-/](\d{1,2})[-/](\d{1,2})", text):
            try:
                return date(int(m.group(1)), int(m.group(2)), int(m.group(3)))
            except ValueError:
                return None
        if m := re.match(r"^(\d{4})(\d{2})(\d{2})$", text):
            try:
                return date(int(m.group(1)), int(m.group(2)), int(m.group(3)))
            except ValueError:
                return None
        return None

    @staticmethod
    def _parse_report_period(raw: Any) -> Optional[tuple[date, int]]:
        """Parse YYYY-MM-DD / YYYYQn / YYYYMMDD report periods into (period_end, lag_days)."""
        text = str(raw or "").strip()
        if not text:
            return None
        if m := re.match(r"^(\d{4})[-/](\d{1,2})[-/](\d{1,2})", text):
            try:
                d = date(int(m.group(1)), int(m.group(2)), int(m.group(3)))
            except ValueError:
                return None
            lag = 30 if d.month <= 3 else (61 if d.month <= 6 else (31 if d.month <= 9 else 120))
            return d, lag
        if m := re.match(r"^(\d{4})Q([1-4])$", text, re.IGNORECASE):
            year, quarter = int(m.group(1)), int(m.group(2))
            q_end = {
                1: (date(year, 3, 31), 30),
                2: (date(year, 6, 30), 61),
                3: (date(year, 9, 30), 31),
                4: (date(year, 12, 31), 120),
            }
            return q_end[quarter]
        if m := re.match(r"^(\d{4})(\d{2})(\d{2})$", text):
            try:
                d = date(int(m.group(1)), int(m.group(2)), int(m.group(3)))
            except ValueError:
                return None
            lag = 30 if d.month <= 3 else (61 if d.month <= 6 else (31 if d.month <= 9 else 120))
            return d, lag
        if m := re.match(r"^(\d{4})H1$", text, re.IGNORECASE):
            return date(int(m.group(1)), 6, 30), 61
        if m := re.match(r"^(\d{4})$", text):
            return date(int(m.group(1)), 12, 31), 120
        return None

    async def get_daily_bars_watermark(self) -> tuple[int, Optional[date]]:
        def _run() -> tuple[int, Optional[date]]:
            cur = self._conn.cursor()
            try:
                row = cur.execute("SELECT COUNT(*), MAX(trade_date) FROM daily_bars").fetchone()
                if not row:
                    return 0, None
                return int(row[0] or 0), row[1]
            finally:
                cur.close()

        return await asyncio.to_thread(_run)

    async def load_stock_bars_for_analog(
        self,
    ) -> list[tuple[str, str, str, list[str], date, float, float, float, float, float, float, float]]:
        def _run() -> list[
            tuple[str, str, str, list[str], date, float, float, float, float, float, float, float]
        ]:
            cur = self._conn.cursor()
            try:
                rows = cur.execute(
                    """
                    SELECT
                        b.ts_code,
                        COALESCE(s.name, b.ts_code),
                        COALESCE(s.industry, ''),
                        COALESCE(s.concepts_json, '[]'),
                        b.trade_date,
                        b.open,
                        b.high,
                        b.low,
                        b.close,
                        b.volume,
                        b.change_pct,
                        COALESCE(NULLIF(b.adj_factor, 0), 1.0)
                    FROM daily_bars b
                    INNER JOIN stocks s ON s.ts_code = b.ts_code
                    WHERE b.ts_code NOT IN (
                        '000001.SH', '399001.SZ', '399006.SZ', '000688.SH',
                        '000300.SH', '000905.SH', '000852.SH', '899050.BJ'
                    )
                    ORDER BY b.ts_code ASC, b.trade_date ASC
                    """
                ).fetchall()
                concepts_cache: dict[str, list[str]] = {}
                result: list[
                    tuple[str, str, str, list[str], date, float, float, float, float, float, float, float]
                ] = []
                for r in rows:
                    raw_concepts = str(r[3] or "[]")
                    parsed = concepts_cache.get(raw_concepts)
                    if parsed is None:
                        parsed = self._parse_concepts_json(raw_concepts)
                        concepts_cache[raw_concepts] = parsed
                    adj = float(r[11]) if r[11] is not None else 1.0
                    if not math.isfinite(adj) or adj <= 0.0:
                        adj = 1.0
                    result.append(
                        (
                            str(r[0]),
                            str(r[1] or r[0]),
                            str(r[2] or ""),
                            list(parsed),
                            r[4],
                            float(r[5]) if r[5] is not None else 0.0,
                            float(r[6]) if r[6] is not None else 0.0,
                            float(r[7]) if r[7] is not None else 0.0,
                            float(r[8]) if r[8] is not None else 0.0,
                            float(r[9]) if r[9] is not None else 0.0,
                            float(r[10]) if r[10] is not None else 0.0,
                            adj,
                        )
                    )
                return result
            finally:
                cur.close()

        return await asyncio.to_thread(_run)

    async def load_stock_bars_for_analog_columnar(
        self,
    ) -> tuple[dict[str, tuple[str, str, list[str]]], dict[str, Any]]:
        """Fast columnar fetch of all non-index daily bars + stock metadata using DuckDB fetchnumpy()."""
        def _run() -> tuple[dict[str, tuple[str, str, list[str]]], dict[str, Any]]:
            cur = self._conn.cursor()
            try:
                meta_rows = cur.execute(
                    "SELECT ts_code, COALESCE(name, ts_code), COALESCE(industry, ''), COALESCE(concepts_json, '[]') FROM stocks"
                ).fetchall()
                concepts_cache: dict[str, list[str]] = {}
                meta: dict[str, tuple[str, str, list[str]]] = {}
                for code, name, industry, raw_cons in meta_rows:
                    raw_str = str(raw_cons or "[]")
                    parsed = concepts_cache.get(raw_str)
                    if parsed is None:
                        parsed = self._parse_concepts_json(raw_str)
                        concepts_cache[raw_str] = parsed
                    meta[str(code)] = (str(name or code), str(industry or ""), list(parsed))

                cols = cur.execute(
                    """
                    SELECT
                        b.ts_code,
                        b.trade_date,
                        b.open,
                        b.high,
                        b.low,
                        b.close,
                        b.volume,
                        b.change_pct,
                        COALESCE(NULLIF(b.adj_factor, 0), 1.0) AS adj_factor
                    FROM daily_bars b
                    INNER JOIN stocks s ON s.ts_code = b.ts_code
                    WHERE b.ts_code NOT IN (
                        '000001.SH', '399001.SZ', '399006.SZ', '000688.SH',
                        '000300.SH', '000905.SH', '000852.SH', '899050.BJ'
                    )
                    ORDER BY b.ts_code ASC, b.trade_date ASC
                    """
                ).fetchnumpy()
                return meta, cols
            finally:
                cur.close()

        return await asyncio.to_thread(_run)

    async def query_market_index_proxy(
        self,
        index_code: str,
        as_of_date: date,
        *,
        limit: int = 25,
        min_stocks: int = 20,
    ) -> list[tuple[date, float]]:
        """Compute an equal-weight daily average return proxy strictly <= as_of_date from local daily_bars."""
        start_bound = as_of_date - timedelta(days=max(60, limit * 3))
        if index_code == "000001.SH":
            universe_clause = "AND s.exchange = 'SH'"
        elif index_code == "399006.SZ":
            universe_clause = "AND s.board = 'CHINEXT'"
        else:
            universe_clause = ""

        def _run() -> list[tuple[date, float]]:
            cur = self._conn.cursor()
            try:
                rows = cur.execute(
                    f"""
                    SELECT b.trade_date, AVG(b.change_pct) AS avg_chg, COUNT(*) AS cnt
                    FROM daily_bars b
                    INNER JOIN stocks s ON s.ts_code = b.ts_code
                    WHERE b.trade_date >= ? AND b.trade_date <= ?
                      AND b.change_pct IS NOT NULL
                      AND b.change_pct BETWEEN -30.0 AND 30.0
                      AND b.ts_code NOT IN (
                          '000001.SH', '399001.SZ', '399006.SZ', '000688.SH',
                          '000300.SH', '000905.SH', '000852.SH', '899050.BJ'
                      )
                      {universe_clause}
                    GROUP BY b.trade_date
                    HAVING COUNT(*) >= ?
                    ORDER BY b.trade_date DESC
                    LIMIT ?
                    """,
                    [start_bound, as_of_date, int(min_stocks), int(limit)],
                ).fetchall()
                out = [
                    (r[0], float(r[1]))
                    for r in rows
                    if r[0] is not None and r[1] is not None and math.isfinite(float(r[1]))
                ]
                out.reverse()
                return out
            finally:
                cur.close()

        return await asyncio.to_thread(_run)

    async def get_market_day_breadth(self, as_of_date: date) -> dict[str, Any]:
        def _run() -> dict[str, Any]:
            cur = self._conn.cursor()
            try:
                rows = cur.execute(
                    """
                    SELECT b.change_pct
                    FROM daily_bars b
                    INNER JOIN stocks s ON s.ts_code = b.ts_code
                    WHERE b.trade_date = ? AND b.change_pct IS NOT NULL
                      AND b.ts_code NOT IN (
                          '000001.SH', '399001.SZ', '399006.SZ', '000688.SH',
                          '000300.SH', '000905.SH', '000852.SH', '899050.BJ'
                      )
                    """,
                    [as_of_date],
                ).fetchall()
                chgs = [float(r[0]) for r in rows if r[0] is not None and math.isfinite(float(r[0]))]
                sample_stocks = len(chgs)
                if sample_stocks == 0:
                    return {
                        "up_count": 0,
                        "down_count": 0,
                        "flat_count": 0,
                        "limit_up_est": 0,
                        "limit_down_est": 0,
                        "median_change_pct": None,
                        "sample_stocks": 0,
                        "low_coverage_note": "该交易日本地股票日线覆盖为 0 只，暂无市场广度数据",
                    }
                up_count = sum(1 for c in chgs if c > 0.0)
                down_count = sum(1 for c in chgs if c < 0.0)
                flat_count = sample_stocks - up_count - down_count
                limit_up_est = sum(1 for c in chgs if c >= 9.5)
                limit_down_est = sum(1 for c in chgs if c <= -9.5)
                median_change_pct = round(float(statistics.median(chgs)), 2)
                note = (
                    f"本地截面仅覆盖 {sample_stocks} 只股票（<50），市场广度仅供参考"
                    if sample_stocks < 50
                    else ""
                )
                return {
                    "up_count": up_count,
                    "down_count": down_count,
                    "flat_count": flat_count,
                    "limit_up_est": limit_up_est,
                    "limit_down_est": limit_down_est,
                    "median_change_pct": median_change_pct,
                    "sample_stocks": sample_stocks,
                    "low_coverage_note": note,
                }
            finally:
                cur.close()

        return await asyncio.to_thread(_run)

    async def query_news_in_range(
        self,
        start_dt: datetime,
        end_dt: datetime,
        *,
        ts_code: Optional[str] = None,
        news_type: Optional[str] = None,
        limit: int = 20,
    ) -> list[NewsItem]:
        canon = normalize_ts_code(ts_code) if ts_code else None
        start_naive = (
            self._to_shanghai_naive(start_dt)
            if isinstance(start_dt, datetime)
            else datetime.combine(start_dt, time.min)
        )
        end_naive = (
            self._to_shanghai_naive(end_dt)
            if isinstance(end_dt, datetime)
            else datetime.combine(end_dt, time.max)
        )
        cap = max(1, int(limit))

        def _run() -> list[NewsItem]:
            cur = self._conn.cursor()
            try:
                where = ["published_at >= ?", "published_at <= ?"]
                params: list[Any] = [start_naive, end_naive]
                if canon:
                    where.append("related_codes_json LIKE ?")
                    params.append(f"%{canon}%")
                if news_type and news_type != "ALL":
                    where.append("news_type = ?")
                    params.append(news_type)
                sql = (
                    "SELECT news_id, news_type, source, published_at, title, content, "
                    "related_codes_json, related_sectors_json, sentiment_hint "
                    f"FROM news_items WHERE {' AND '.join(where)} ORDER BY published_at DESC LIMIT ?"
                )
                params.append(cap)
                rows = cur.execute(sql, params).fetchall()
                return [
                    NewsItem(
                        news_id=r[0],
                        news_type=r[1],
                        source=r[2],
                        published_at=(
                            r[3].replace(tzinfo=SHANGHAI_TZ)
                            if isinstance(r[3], datetime) and r[3].tzinfo is None
                            else r[3]
                        ),
                        title=r[4],
                        content=r[5] or "",
                        related_codes=json.loads(r[6] or "[]"),
                        related_sectors=json.loads(r[7] or "[]"),
                        sentiment_hint=r[8],
                    )
                    for r in rows
                ]
            finally:
                cur.close()

        return await asyncio.to_thread(_run)

    async def query_lhb_in_range(
        self,
        ts_code: str,
        start_date: date,
        end_date: date,
        limit: int = 10,
    ) -> list[dict[str, Any]]:
        canon = normalize_ts_code(ts_code)
        cap = max(1, int(limit))

        def _run() -> list[dict[str, Any]]:
            cur = self._conn.cursor()
            try:
                rows = cur.execute(
                    """
                    SELECT ts_code, trade_date, name, close, change_pct, reason,
                           buy_total, sell_total, net_buy, inst_net_buy, seats_json
                    FROM dragon_tiger_records
                    WHERE ts_code = ? AND trade_date >= ? AND trade_date <= ?
                    ORDER BY trade_date DESC
                    LIMIT ?
                    """,
                    [canon, start_date, end_date, cap],
                ).fetchall()
                return [self._row_to_lhb(r).model_dump(mode="json") for r in rows]
            finally:
                cur.close()

        return await asyncio.to_thread(_run)

    async def query_latest_financial_before(
        self,
        ts_code: str,
        as_of_date: date,
    ) -> Optional[dict[str, Any]]:
        canon = normalize_ts_code(ts_code)

        def _run() -> Optional[dict[str, Any]]:
            cur = self._conn.cursor()
            try:
                rows = cur.execute(
                    "SELECT ts_code, report_period, revenue, revenue_yoy, net_profit, net_profit_yoy, "
                    "deducted_net_profit, gross_margin, net_margin, roe, ocf_to_net_profit, debt_ratio, "
                    "guidance_summary, quarters_json, segments_json, announcement_date "
                    "FROM financial_reports WHERE ts_code = ? ORDER BY report_period DESC",
                    [canon],
                ).fetchall()
                if not rows:
                    return None

                # Candidate tuple: (period_end, priority [1=full row, 0=quarter fallback], report_period, payload)
                candidates: list[tuple[date, int, str, dict[str, Any]]] = []

                for r in rows:
                    parsed_row = self._parse_report_period(r[1])
                    try:
                        raw_quarters = json.loads(r[13] or "[]")
                        if not isinstance(raw_quarters, list):
                            raw_quarters = []
                    except Exception:
                        raw_quarters = []

                    # Extract any disclosed quarters within quarters_json (zero lookahead)
                    explicit_by_period_end: dict[date, date] = {}
                    disclosed_quarters: list[dict[str, Any]] = []
                    for q in raw_quarters:
                        if not isinstance(q, dict):
                            continue
                        q_parsed = self._parse_report_period(q.get("period"))
                        if q_parsed is None:
                            continue
                        q_end, q_lag = q_parsed
                        q_explicit: Optional[date] = None
                        for key in ("announcement_date", "announce_date", "notice_date", "pub_date"):
                            d_val = self._parse_optional_date(q.get(key))
                            if d_val is not None and d_val >= q_end:
                                q_explicit = d_val
                                explicit_by_period_end.setdefault(q_end, d_val)
                                break
                        q_disc = q_explicit if q_explicit is not None else (q_end + timedelta(days=q_lag))
                        if q_disc <= as_of_date:
                            disclosed_quarters.append(q)
                            candidates.append(
                                (
                                    q_end,
                                    0,
                                    str(q.get("period") or ""),
                                    {
                                        "ts_code": str(r[0]),
                                        "report_period": str(q.get("period") or ""),
                                        "announcement_date": q_explicit.isoformat() if q_explicit else None,
                                        "effective_disclosure_date": q_disc.isoformat(),
                                        "revenue": q.get("revenue"),
                                        "revenue_yoy": q.get("revenue_yoy"),
                                        "net_profit": q.get("net_profit"),
                                        "net_profit_yoy": q.get("net_profit_yoy"),
                                        "deducted_net_profit": None,
                                        "gross_margin": None,
                                        "net_margin": None,
                                        "roe": None,
                                        "ocf_to_net_profit": None,
                                        "debt_ratio": None,
                                        "guidance_summary": None,
                                        "quarters": [q],
                                        "revenue_segments": [],
                                    },
                                )
                            )

                    if parsed_row is None:
                        continue
                    period_end, lag_days = parsed_row
                    row_explicit = self._parse_optional_date(r[15])
                    if row_explicit is not None and row_explicit < period_end:
                        row_explicit = None
                    if row_explicit is None:
                        row_explicit = explicit_by_period_end.get(period_end)
                    disclosure_date = (
                        row_explicit if row_explicit is not None else (period_end + timedelta(days=lag_days))
                    )
                    if disclosure_date <= as_of_date:
                        try:
                            segments = json.loads(r[14] or "[]")
                            if not isinstance(segments, list):
                                segments = []
                        except Exception:
                            segments = []
                        candidates.append(
                            (
                                period_end,
                                1,
                                str(r[1]),
                                {
                                    "ts_code": str(r[0]),
                                    "report_period": str(r[1]),
                                    "announcement_date": row_explicit.isoformat() if row_explicit else None,
                                    "effective_disclosure_date": disclosure_date.isoformat(),
                                    "revenue": r[2],
                                    "revenue_yoy": r[3],
                                    "net_profit": r[4],
                                    "net_profit_yoy": r[5],
                                    "deducted_net_profit": r[6],
                                    "gross_margin": r[7],
                                    "net_margin": r[8],
                                    "roe": r[9],
                                    "ocf_to_net_profit": r[10],
                                    "debt_ratio": r[11],
                                    "guidance_summary": r[12],
                                    "quarters": disclosed_quarters,
                                    "revenue_segments": segments,
                                },
                            )
                        )

                if not candidates:
                    return None
                best = max(candidates, key=lambda item: (item[0], item[1], item[2]))
                return best[3]
            finally:
                cur.close()

        return await asyncio.to_thread(_run)

    async def list_distinct_industries_and_concepts(self) -> tuple[list[str], list[str]]:
        def _run() -> tuple[list[str], list[str]]:
            cur = self._conn.cursor()
            try:
                ind_rows = cur.execute(
                    "SELECT DISTINCT TRIM(industry) FROM stocks "
                    "WHERE industry IS NOT NULL AND TRIM(industry) <> ''"
                ).fetchall()
                industries = sorted({str(r[0]).strip() for r in ind_rows if str(r[0] or "").strip()})

                con_rows = cur.execute(
                    "SELECT concepts_json FROM stocks "
                    "WHERE concepts_json IS NOT NULL AND concepts_json <> '' AND concepts_json <> '[]'"
                ).fetchall()
                concepts_set: set[str] = set()
                for r in con_rows:
                    concepts_set.update(self._parse_concepts_json(r[0]))
                return industries, sorted(concepts_set)
            finally:
                cur.close()

        return await asyncio.to_thread(_run)

    async def get_stock_codes_by_sector(
        self,
        *,
        industry: str = "",
        concept: str = "",
    ) -> list[str]:
        target_ind = industry.strip()
        target_con = concept.strip()
        if not target_ind and not target_con:
            return []

        def _run() -> list[str]:
            cur = self._conn.cursor()
            try:
                rows = cur.execute(
                    "SELECT ts_code, industry, concepts_json FROM stocks ORDER BY ts_code ASC"
                ).fetchall()
                matched: list[str] = []
                for ts_code, ind, concepts_json in rows:
                    if target_ind and str(ind or "").strip() != target_ind:
                        continue
                    if target_con and target_con not in self._parse_concepts_json(concepts_json):
                        continue
                    matched.append(str(ts_code))
                return matched
            finally:
                cur.close()

        return await asyncio.to_thread(_run)

    async def list_hot_concept_names(self, limit: int = 40) -> list[str]:
        cap = max(1, int(limit))

        def _run() -> list[str]:
            cur = self._conn.cursor()
            try:
                latest_row = cur.execute(
                    """
                    SELECT COALESCE(
                        MAX(CASE WHEN date_basis IN ('upstream', 'verified_request') THEN trade_date END),
                        MAX(trade_date)
                    )
                    FROM sector_quotes
                    WHERE sector_type = 'CONCEPT'
                    """
                ).fetchone()
                if not latest_row or latest_row[0] is None:
                    return []
                rows = cur.execute(
                    """
                    SELECT name
                    FROM sector_quotes
                    WHERE sector_type = 'CONCEPT' AND trade_date = ? AND TRIM(name) <> ''
                    ORDER BY change_pct DESC, COALESCE(amount, 0) DESC, name ASC
                    """,
                    [latest_row[0]],
                ).fetchall()
                names = list(dict.fromkeys(str(r[0]).strip() for r in rows if str(r[0] or "").strip()))
                return names[:cap]
            finally:
                cur.close()

        return await asyncio.to_thread(_run)

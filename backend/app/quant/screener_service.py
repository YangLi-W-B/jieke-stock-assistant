from __future__ import annotations

import asyncio
import json
import re
import shutil
import time
import uuid
from datetime import date, datetime, timedelta
from typing import Any, Literal, Optional

from app.ai.llm_gateway import LlmGateway, LlmUnavailableError
from app.core.calendar import SHANGHAI_TZ, TradingCalendar
from app.quant.fields import FIELD_MAP, SCREENER_FIELDS
from app.quant.market_context import MarketContext
from app.quant.models import (
    Candidate,
    ConditionGroup,
    ConditionRule,
    NlTranslateResult,
    ScreenerInputCoverage,
    ScreenerRunResult,
    SortSpec,
    StrategyRecord,
    StrategyType,
    StrategyVersionRecord,
    ValidationReport,
)
from app.quant.presets import PRESET_STRATEGIES
from app.quant.screener_engine import condition_field_coverage, evaluate_condition_strategy
from app.quant.store import QuantStore
from app.quant.subprocess_runner import SubprocessRunner
from app.quant.validator import validate_strategy
from app.storage.duckdb_store import DuckDBWarehouse

_JSON_BLOCK_RE = re.compile(r"```(?:json)?\s*(\{.*?\})\s*```", re.DOTALL)


def _extract_json_obj(text: str) -> Optional[dict[str, Any]]:
    raw = text.strip()
    m = _JSON_BLOCK_RE.search(raw)
    if m:
        raw = m.group(1)
    else:
        start = raw.find("{")
        end = raw.rfind("}")
        if start != -1 and end > start:
            raw = raw[start : end + 1]
    try:
        parsed = json.loads(raw)
        return parsed if isinstance(parsed, dict) else None
    except json.JSONDecodeError:
        return None


def _heuristic_nl_parse(query: str, target_mode: StrategyType) -> tuple[str, str, ConditionGroup, str, SortSpec]:
    """Deterministic fallback parser when no LLM provider is available."""
    q = query.strip()
    rules: list[ConditionRule] = []
    notes: list[str] = []
    sort_spec = SortSpec(field="change_pct", direction="desc")

    if any(k in q for k in ("非ST", "剔除ST", "不要ST", "去掉ST", "排除ST")) or "ST" not in q.upper():
        rules.append(ConditionRule(field="is_st", op="==", value=False))
        notes.append("剔除 ST 标的")

    # Match multi-day returns FIRST (e.g., "近20日涨幅大于5%" / "近5日涨幅>3%") and strip them before matching daily change_pct
    q_for_daily = q
    if m := re.search(r"近\s*20\s*日涨幅[大高超>大于=以上]*\s*(\d+(?:\.\d+)?)\s*%?", q):
        val = float(m.group(1))
        rules.append(ConditionRule(field="return_20d", op=">=", value=val))
        notes.append(f"近 20 日涨幅 >= {val}%")
        sort_spec = SortSpec(field="return_20d", direction="desc")
        q_for_daily = q_for_daily.replace(m.group(0), "")
    if m := re.search(r"近\s*5\s*日涨幅[大高超>大于=以上]*\s*(\d+(?:\.\d+)?)\s*%?", q_for_daily):
        val = float(m.group(1))
        rules.append(ConditionRule(field="return_5d", op=">=", value=val))
        notes.append(f"近 5 日涨幅 >= {val}%")
        q_for_daily = q_for_daily.replace(m.group(0), "")

    if m := re.search(r"涨幅[大高超>大于=以上]*\s*(\d+(?:\.\d+)?)\s*%?", q_for_daily):
        val = float(m.group(1))
        rules.append(ConditionRule(field="change_pct", op=">=", value=val))
        notes.append(f"当日涨幅 >= {val}%")
    elif "翻红" in q_for_daily or "上涨" in q_for_daily:
        rules.append(ConditionRule(field="change_pct", op=">", value=0.0))
        notes.append("当日上涨")

    if "20日新高" in q or "突破" in q:
        rules.append(ConditionRule(field="breakout_20d_high", op="==", value=True))
        notes.append("突破 20 日新高")

    if "放量" in q or "量比" in q:
        ratio = 1.5
        if m := re.search(r"量比[大高超>=]*\s*(\d+(?:\.\d+)?)", q):
            ratio = float(m.group(1))
        rules.append(ConditionRule(field="volume_ratio_5d", op=">=", value=ratio))
        notes.append(f"5 日量比 >= {ratio}")
        sort_spec = SortSpec(field="volume_ratio_5d", direction="desc")

    if "多头" in q or "均线" in q:
        rules.append(ConditionRule(field="ma5_above_ma20", op="==", value=True))
        notes.append("MA5 在 MA20 上方")

    if "MACD" in q.upper():
        rules.append(ConditionRule(field="macd_hist", op=">", value=0.0))
        notes.append("MACD 红柱")

    if "超卖" in q or "RSI" in q.upper():
        rules.append(ConditionRule(field="rsi14", op="<=", value=38.0))
        notes.append("RSI(14) <= 38")
        sort_spec = SortSpec(field="rsi14", direction="asc")

    if "机构" in q or "龙虎榜" in q:
        rules.append(ConditionRule(field="lhb_5d_inst_net_yi", op=">=", value=0.3))
        notes.append("近 5 日龙虎榜机构净买 >= 0.3 亿")
        sort_spec = SortSpec(field="lhb_5d_inst_net_yi", direction="desc")

    if "创业板" in q:
        rules.append(ConditionRule(field="board", op="==", value="CHINEXT"))
        notes.append("限定创业板")
    elif "科创板" in q:
        rules.append(ConditionRule(field="board", op="==", value="STAR"))
        notes.append("限定科创板")
    elif "主板" in q:
        rules.append(ConditionRule(field="board", op="==", value="MAIN"))
        notes.append("限定主板")

    for kw in ("算力", "AI", "光模块", "半导体", "机器人", "消费", "新能源", "白酒"):
        if kw.lower() in q.lower():
            rules.append(ConditionRule(field="concepts", op="contains", value=kw))
            notes.append(f"概念包含「{kw}」（静态快照，仅实盘）")
            break

    if len(rules) <= 1:
        rules.append(ConditionRule(field="change_pct", op=">=", value=1.5))
        notes.append("默认补充当日涨幅 >= 1.5%")

    group = ConditionGroup(logic="AND", rules=rules)
    explanation = "规则引擎本地解析（未配置大模型时自动回退）：" + "；".join(notes)
    py_code = ""
    if target_mode == "python":
        py_code = (
            "def select(ctx):\n"
            "    \"\"\"AI 草稿（请人工审阅后再点击运行）\"\"\"\n"
            "    df = ctx.features_frame()\n"
            "    if df.is_empty():\n"
            "        return []\n"
            "    sub = df.filter((ctx.pl.col('is_st') == False) & (ctx.pl.col('change_pct') >= 1.5))\n"
            "    return [\n"
            "        {\n"
            "            'ts_code': r['ts_code'],\n"
            "            'score': float(r.get('change_pct') or 0.0),\n"
            "            'matched_reasons': ['自定义条件命中'],\n"
            "        }\n"
            "        for r in sub.sort('change_pct', descending=True).head(30).to_dicts()\n"
            "    ]\n"
        )
    return (f"选股：{q[:18]}", explanation, group, py_code, sort_spec)


class ScreenerService:
    """Orchestrates M4 three-tier stateless strategy screening with strict 1A anti-lookahead checks."""

    def __init__(
        self,
        store: QuantStore,
        warehouse: DuckDBWarehouse,
        subprocess_runner: SubprocessRunner,
        llm_gateway: LlmGateway,
        calendar: TradingCalendar,
    ) -> None:
        self.store = store
        self.warehouse = warehouse
        self.runner = subprocess_runner
        self.llm_gateway = llm_gateway
        self.calendar = calendar

    async def seed_presets(self) -> None:
        await self.store.seed_preset_strategies(PRESET_STRATEGIES)

    async def get_field_catalog(self) -> dict[str, Any]:
        cov = await self.warehouse.get_coverage_stats()
        return {
            "fields": [f.model_dump() for f in SCREENER_FIELDS],
            "coverage": cov,
        }

    async def list_strategies(self) -> list[StrategyRecord]:
        items = await self.store.list_strategies()
        cov = await self.warehouse.get_coverage_stats()
        refreshed: list[StrategyRecord] = []
        for s in items:
            rep = validate_strategy(s.strategy_type, s.condition_group, s.python_code, cov)
            refreshed.append(
                s.model_copy(
                    update={
                        "live_only": rep.live_only,
                        "live_only_reasons": rep.live_only_reasons,
                    }
                )
            )
        return refreshed

    async def get_strategy(self, strategy_id: str) -> Optional[StrategyRecord]:
        return await self.store.get_strategy(strategy_id)

    async def list_versions(self, strategy_id: str) -> list[StrategyVersionRecord]:
        return await self.store.list_strategy_versions(strategy_id)

    async def delete_strategy(self, strategy_id: str) -> bool:
        return await self.store.delete_strategy(strategy_id)

    async def validate_draft(
        self,
        strategy_type: StrategyType,
        condition_group: Optional[ConditionGroup] = None,
        python_code: str = "",
    ) -> ValidationReport:
        cov = await self.warehouse.get_coverage_stats()
        return validate_strategy(strategy_type, condition_group, python_code, cov)

    async def save_strategy(
        self,
        *,
        strategy_id: Optional[str] = None,
        name: str,
        description: str = "",
        strategy_type: StrategyType = "condition",
        condition_group: Optional[ConditionGroup] = None,
        python_code: str = "",
        sort_spec: Optional[SortSpec] = None,
        max_candidates: int = 50,
        note: str = "",
    ) -> tuple[StrategyRecord, ValidationReport]:
        report = await self.validate_draft(strategy_type, condition_group, python_code)
        if report.errors:
            raise ValueError("；".join(report.errors))
        rec = await self.store.upsert_strategy(
            strategy_id=strategy_id,
            name=name,
            description=description,
            strategy_type=strategy_type,
            condition_group=condition_group,
            python_code=python_code,
            sort_spec=sort_spec,
            max_candidates=max_candidates,
            live_only=report.live_only,
            live_only_reasons=report.live_only_reasons,
            note=note,
        )
        return rec, report

    def _resolve_as_of_date(self, requested: Optional[date], cov: dict[str, Any], now: datetime) -> date:
        market_day = self.calendar.market_data_day(now)
        if requested is not None:
            if requested > now.date():
                raise ValueError("评估日不能晚于今天")
            return min(self.calendar.last_trading_day(requested), market_day)
        daily_cov = cov.get("daily_bars") or {}
        max_d = daily_cov.get("full_market_max_date") or daily_cov.get("max_date")
        if max_d:
            try:
                return min(date.fromisoformat(str(max_d)[:10]), market_day)
            except ValueError:
                pass
        return market_day

    async def run_strategy(
        self,
        *,
        strategy_id: Optional[str] = None,
        draft: Optional[dict[str, Any]] = None,
        as_of_date: Optional[date] = None,
        cancel_event: Optional[asyncio.Event] = None,
    ) -> ScreenerRunResult:
        t0 = time.perf_counter()
        if strategy_id and draft is None:
            rec = await self.store.get_strategy(strategy_id)
            if rec is None:
                raise ValueError(f"策略不存在：{strategy_id}")
            s_type: StrategyType = rec.strategy_type
            cg = rec.condition_group
            py_code = rec.python_code
            ss = rec.sort_spec
            max_cands = rec.max_candidates
            s_name = rec.name
            sid = rec.strategy_id
        elif draft is not None:
            s_type = draft.get("strategy_type", "condition")
            raw_cg = draft.get("condition_group")
            cg = ConditionGroup.model_validate(raw_cg) if raw_cg else ConditionGroup()
            py_code = str(draft.get("python_code") or "")
            raw_ss = draft.get("sort_spec")
            ss = SortSpec.model_validate(raw_ss) if raw_ss else SortSpec()
            max_cands = int(draft.get("max_candidates") or 50)
            s_name = str(draft.get("name") or "临时草稿")
            sid = draft.get("strategy_id")
        else:
            raise ValueError("必须提供 strategy_id 或 draft 参数")

        cov = await self.warehouse.get_coverage_stats()
        report = validate_strategy(s_type, cg, py_code, cov)
        if report.errors:
            raise ValueError("；".join(report.errors))

        now = datetime.now(SHANGHAI_TZ)
        market_day = self.calendar.market_data_day(now)
        eff_date = self._resolve_as_of_date(as_of_date, cov, now)
        historical_request = as_of_date is not None and eff_date < market_day
        include_current_snapshots = self.calendar.last_trading_day(eff_date) == market_day
        lookback_start = eff_date - timedelta(days=200)
        tables = sorted(set(report.required_tables) | {"stocks", "daily_bars"})
        if not include_current_snapshots and "financial_reports" in tables:
            tables.remove("financial_reports")
        slice_dir = self.runner.tmp_root / f"screen_{uuid.uuid4().hex[:10]}"
        field_coverage: dict[str, int] = {}

        if s_type == "condition":
            try:
                await self.warehouse.export_quant_slice(
                    slice_dir,
                    end_date=eff_date,
                    start_date=lookback_start,
                    tables=tables,
                )

                def _eval_sync() -> tuple[int, date | None, dict[str, int], list[Candidate]]:
                    ctx = MarketContext(
                        slice_dir, as_of_date=eff_date, include_current_snapshots=include_current_snapshots,
                    )
                    feat = ctx.features_frame()
                    cands = evaluate_condition_strategy(ctx, cg, ss, max_candidates=max_cands)
                    input_date = feat["trade_date"].max() if not feat.is_empty() else None
                    return feat.height, input_date, condition_field_coverage(feat, cg, ss), cands

                total_scanned, input_day, field_coverage, candidates = await asyncio.to_thread(_eval_sync)
            finally:
                shutil.rmtree(slice_dir, ignore_errors=True)
        else:
            # Python strategies ALWAYS execute in isolated subprocess with secret stripping & timeout kill
            try:
                await self.warehouse.export_quant_slice(
                    slice_dir,
                    end_date=eff_date,
                    start_date=lookback_start,
                    tables=tables,
                )
                job_id = f"py_{uuid.uuid4().hex[:10]}"
                sub_res = await self.runner.run_job(
                    job_id,
                    "screener_py",
                    {
                        "as_of_date": eff_date.isoformat(),
                        "python_code": py_code,
                        "max_candidates": max_cands,
                        "include_current_snapshots": include_current_snapshots,
                    },
                    slice_dir=slice_dir,
                    timeout_seconds=25.0,
                    memory_limit_mb=1024,
                    cancel_event=cancel_event,
                )
            finally:
                shutil.rmtree(slice_dir, ignore_errors=True)
            if not sub_res.ok:
                raise RuntimeError(sub_res.error or "Python 策略执行失败")
            total_scanned = int(sub_res.data.get("total_scanned") or 0)
            raw_day = sub_res.data.get("daily_bar_date")
            input_day = date.fromisoformat(raw_day) if raw_day else None
            candidates = [Candidate.model_validate(c) for c in (sub_res.data.get("candidates") or [])]

        elapsed_ms = int((time.perf_counter() - t0) * 1000)
        catalog_total = int(cov.get("stocks_count") or 0)
        expected_day = self.calendar.last_trading_day(eff_date) if historical_request else market_day
        incomplete = (
            not total_scanned or input_day != expected_day
            or (not historical_request and total_scanned < catalog_total)
            or any(covered < total_scanned for covered in field_coverage.values())
        )
        return ScreenerRunResult(
            strategy_id=sid,
            strategy_name=s_name,
            as_of_date=eff_date,
            elapsed_ms=elapsed_ms,
            total_scanned=total_scanned,
            validation=report,
            candidates=candidates,
            coverage=ScreenerInputCoverage(
                current_catalog_total=catalog_total, daily_bar_date=input_day, daily_bar_count=total_scanned,
                historical_request=historical_request, fields=field_coverage, dependencies_known=s_type == "condition",
                incomplete=incomplete,
            ),
        )

    async def translate_natural_language(
        self,
        query: str,
        target_mode: Literal["condition", "python"] = "condition",
    ) -> NlTranslateResult:
        text = query.strip()
        if not text:
            raise ValueError("请输入选股思路描述")

        field_brief = ", ".join(
            f"{f.name}({f.label},{f.value_type},{'可回测' if f.backtest_supported else 'live_only'})"
            for f in SCREENER_FIELDS
        )
        sys_prompt = (
            "你是 A 股量化选股策略翻译器。把用户的中文选股思路准确翻译为严格 JSON，不要输出多余解释。\n"
            f"可用标准字段：{field_brief}\n"
            "注意：不要虚构股票数据；如果用户选择了 python 模式，仅输出 def select(ctx) 代码草稿供用户审阅。\n"
        )
        if target_mode == "condition":
            user_msg = (
                f"选股思路：{text}\n"
                '请返回严格 JSON：{"name":"策略简称","explanation":"中文逻辑说明",'
                '"condition_group":{"logic":"AND","rules":[{"field":"字段名","op":">=|<=|>|<|==|!=|contains","value":数值或布尔或文本}]},'
                '"sort_spec":{"field":"排序字段","direction":"desc"}}'
            )
        else:
            user_msg = (
                f"选股思路（目标：Python 无状态选股脚本草稿）：{text}\n"
                "合约：def select(ctx) -> list[dict]，ctx.features_frame() 返回截至 as_of_date 的 Polars DataFrame，ctx.pl 为 polars 模块。\n"
                '请返回严格 JSON：{"name":"策略简称","explanation":"中文逻辑说明","python_code":"def select(ctx):\\n    ..."}'
            )

        used_llm = False
        name = ""
        explanation = ""
        cg: Optional[ConditionGroup] = None
        py_code = ""
        ss = SortSpec()

        try:
            comp = await self.llm_gateway.complete_chat(
                scene="screener_nl",
                system_prompt=sys_prompt,
                messages=[{"role": "user", "content": user_msg}],
                temperature=0.1,
                max_tokens=1024,
            )
            parsed = _extract_json_obj(comp.content)
            if parsed:
                used_llm = True
                name = str(parsed.get("name") or f"AI 选股：{text[:16]}")
                explanation = str(parsed.get("explanation") or "由大模型翻译生成，请检查条件后再执行。")
                if target_mode == "condition" and isinstance(parsed.get("condition_group"), dict):
                    raw_cg = ConditionGroup.model_validate(parsed["condition_group"])

                    def _sanitize_group(g: ConditionGroup) -> ConditionGroup:
                        return ConditionGroup(
                            logic=g.logic,
                            rules=[r for r in g.rules if r.field in FIELD_MAP],
                            groups=[sub for sub in (_sanitize_group(sg) for sg in g.groups) if sub.rules or sub.groups],
                        )

                    sanitized = _sanitize_group(raw_cg)
                    if sanitized.rules or sanitized.groups:
                        cg = sanitized
                        if isinstance(parsed.get("sort_spec"), dict):
                            ss = SortSpec.model_validate(parsed["sort_spec"])
                    else:
                        used_llm = False
                elif target_mode == "python" and parsed.get("python_code"):
                    py_code = str(parsed["python_code"])
        except (LlmUnavailableError, Exception):
            used_llm = False

        if not used_llm or (target_mode == "condition" and cg is None) or (target_mode == "python" and not py_code.strip()):
            name, explanation, fallback_cg, fallback_py, ss = _heuristic_nl_parse(text, target_mode)
            if target_mode == "condition":
                cg = fallback_cg
            else:
                py_code = fallback_py

        cov = await self.warehouse.get_coverage_stats()
        validation = validate_strategy(target_mode, cg, py_code, cov)
        return NlTranslateResult(
            name=name,
            explanation=explanation,
            target_mode=target_mode,
            condition_group=cg if target_mode == "condition" else None,
            python_code=py_code if target_mode == "python" else "",
            sort_spec=ss,
            validation=validation,
            used_llm=used_llm,
            auto_executed=False,
        )

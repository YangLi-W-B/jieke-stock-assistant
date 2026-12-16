from __future__ import annotations

import ast
import re
from datetime import date
from typing import Any, Optional

from app.quant.fields import FIELD_MAP
from app.quant.models import ConditionGroup, StrategyType, ValidationReport

_BANNED_IMPORTS = {
    "subprocess",
    "socket",
    "ctypes",
    "shutil",
    "http",
    "urllib",
    "requests",
    "httpx",
    "duckdb",
    "sqlite3",
    "multiprocessing",
    "os",
    "sys",
    "pathlib",
    "importlib",
}
_BANNED_CALLS = {"eval", "exec", "compile", "__import__", "open"}
_STATIC_SNAPSHOT_PATTERNS = [
    (re.compile(r"concepts_json|['\"]concepts['\"]"), "脚本引用了当前静态概念字段（concepts），无历史时点切片，仅支持实盘选股"),
    (re.compile(r"['\"]industry['\"]"), "脚本引用了当前静态行业字段（industry），无历史变更时点记录，仅支持实盘选股"),
    (re.compile(r"ctx\.financials\s*\(|financial_reports"), "脚本调用了无公告时点切片的财报快照（ctx.financials），仅支持实盘选股"),
    (re.compile(r"latest_pe_ttm|latest_total_mv_yi|latest_revenue_yoy|latest_roe"), "脚本引用了静态快照财务/估值字段，仅支持实盘选股"),
    (re.compile(r"['\"](?<!hist_)(?<!latest_)(pe_ttm|pb|total_mv|circ_mv)['\"]"), "脚本引用了 stocks 表中的当前静态估值列（pe_ttm/pb/total_mv/circ_mv），请改用 hist_* 历史估值字段以支持回测"),
    (re.compile(r"\bLIVE_ONLY\s*=\s*True\b"), "脚本显式声明 LIVE_ONLY = True，仅支持实盘选股"),
]


def _collect_rules(group: Optional[ConditionGroup]) -> list[str]:
    if group is None:
        return []
    fields: list[str] = [r.field for r in group.rules]
    for sub in group.groups:
        fields.extend(_collect_rules(sub))
    return fields


def _parse_iso_date(val: Any) -> Optional[date]:
    if not val:
        return None
    if isinstance(val, date):
        return val
    try:
        return date.fromisoformat(str(val)[:10])
    except ValueError:
        return None


def validate_strategy(
    strategy_type: StrategyType,
    condition_group: Optional[ConditionGroup],
    python_code: str,
    coverage_stats: Optional[dict[str, Any]] = None,
) -> ValidationReport:
    """Validate strategy syntax, 1A anti-lookahead live_only constraints, and historical coverage window."""
    cov = coverage_stats or {}
    live_reasons: list[str] = []
    warnings: list[str] = []
    errors: list[str] = []
    required_tables: set[str] = {"stocks", "daily_bars"}

    if strategy_type == "condition":
        used_fields = _collect_rules(condition_group)
        if not used_fields:
            warnings.append("尚未配置筛选条件，将返回全市场排序靠前的标的")
        for fname in used_fields:
            meta = FIELD_MAP.get(fname)
            if meta is None:
                errors.append(f"未知筛选字段：{fname}")
                continue
            if not meta.backtest_supported:
                reason = meta.live_only_reason or f"字段「{meta.label}」为静态快照，不支持历史回测"
                if reason not in live_reasons:
                    live_reasons.append(reason)
            if meta.required_table not in ("stocks", "stocks_static"):
                required_tables.add(meta.required_table)
    else:
        code = (python_code or "").strip()
        if not code:
            errors.append("Python 策略代码不能为空，需定义 def select(ctx)")
        else:
            try:
                tree = ast.parse(code)
            except SyntaxError as exc:
                errors.append(f"Python 语法错误（第 {exc.lineno} 行）：{exc.msg}")
                tree = None

            if tree is not None:
                has_select = any(
                    isinstance(node, ast.FunctionDef) and node.name == "select"
                    for node in tree.body
                )
                if not has_select:
                    errors.append("Python 策略必须定义顶层函数 def select(ctx) -> list[dict]")

                for node in ast.walk(tree):
                    if isinstance(node, ast.Import):
                        for alias in node.names:
                            root = alias.name.split(".")[0]
                            if root in _BANNED_IMPORTS:
                                errors.append(f"禁止导入受限模块：{root}")
                    elif isinstance(node, ast.ImportFrom) and node.module:
                        root = node.module.split(".")[0]
                        if root in _BANNED_IMPORTS:
                            errors.append(f"禁止导入受限模块：{root}")
                    elif isinstance(node, ast.Call) and isinstance(node.func, ast.Name):
                        if node.func.id in _BANNED_CALLS:
                            errors.append(f"禁止调用危险内置函数：{node.func.id}")

            # Detect optional historical table usage in Python strategy
            if "dragon_tiger" in code:
                required_tables.add("dragon_tiger_records")
            if "valuations" in code:
                required_tables.add("daily_valuation_snapshots")
            if "fund_flows" in code:
                required_tables.add("fund_flows")
            if "limit_ups" in code:
                required_tables.add("limit_up_items")
            if "financials" in code:
                required_tables.add("financial_reports")

            for pattern, reason in _STATIC_SNAPSHOT_PATTERNS:
                if pattern.search(code) and reason not in live_reasons:
                    live_reasons.append(reason)

    # Intersect historical date windows for all dated tables required by the strategy
    dated_tables = [
        t
        for t in sorted(required_tables)
        if t in ("daily_bars", "daily_valuation_snapshots", "dragon_tiger_records", "fund_flows", "limit_up_items")
    ]
    avail_start: Optional[date] = None
    avail_end: Optional[date] = None

    for tbl in dated_tables:
        info = cov.get(tbl)
        if not info or not info.get("rows"):
            if tbl == "daily_bars":
                warnings.append("本地日线历史尚未同步，请先在系统设置中同步历史数据")
            else:
                reason = f"策略依赖历史表 {tbl}，当前尚无沉淀历史数据，暂仅支持实盘筛选（live_only）"
                if reason not in live_reasons:
                    live_reasons.append(reason)
            continue
        mn = _parse_iso_date(info.get("min_date"))
        mx = _parse_iso_date(info.get("full_market_max_date") or info.get("max_date"))
        if mn is not None:
            avail_start = mn if avail_start is None else max(avail_start, mn)
        if mx is not None:
            avail_end = mx if avail_end is None else min(avail_end, mx)

    if avail_start and avail_end and avail_start > avail_end:
        reason = "策略依赖的多张历史数据表时间区间无交集，暂仅支持实盘筛选"
        if reason not in live_reasons:
            live_reasons.append(reason)
        avail_start = None
        avail_end = None

    return ValidationReport(
        live_only=bool(live_reasons),
        live_only_reasons=live_reasons,
        required_tables=sorted(required_tables),
        available_start_date=avail_start,
        available_end_date=avail_end,
        warnings=warnings,
        errors=errors,
    )

from __future__ import annotations

from typing import Any

import polars as pl

from app.core.rules import normalize_ts_code
from app.quant.fields import FIELD_MAP
from app.quant.market_context import MarketContext
from app.quant.models import Candidate, ConditionGroup, ConditionRule, SortSpec
from app.quant.validator import validate_strategy


def _coerce_bool(val: Any) -> bool:
    if isinstance(val, bool):
        return val
    return str(val).strip().lower() in ("true", "1", "yes", "y", "是")


def _rule_to_expr(rule: ConditionRule, available_cols: set[str]) -> pl.Expr:
    if rule.field not in available_cols:
        return pl.lit(None, dtype=pl.Boolean)
    col = pl.col(rule.field)
    meta = FIELD_MAP.get(rule.field)
    vtype = meta.value_type if meta else "number"

    if vtype == "bool":
        target = _coerce_bool(rule.value)
        if rule.op == "!=":
            return col != target
        return col == target

    if vtype == "string":
        if rule.op == "in":
            vals = rule.value if isinstance(rule.value, list) else [x.strip() for x in str(rule.value).split(",") if x.strip()]
            return col.cast(pl.Utf8).is_in(vals)
        text = str(rule.value or "").strip()
        if rule.op == "contains":
            return col.cast(pl.Utf8).str.contains(text, literal=True)
        if rule.op == "!=":
            return col.cast(pl.Utf8) != text
        return col.cast(pl.Utf8) == text

    # Numeric comparison
    try:
        num = float(rule.value)
    except (TypeError, ValueError):
        return pl.lit(False)
    cnum = col.cast(pl.Float64)
    if rule.op == ">":
        return cnum.is_not_null() & (cnum > num)
    if rule.op == ">=":
        return cnum.is_not_null() & (cnum >= num)
    if rule.op == "<":
        return cnum.is_not_null() & (cnum < num)
    if rule.op == "<=":
        return cnum.is_not_null() & (cnum <= num)
    if rule.op == "!=":
        return cnum.is_not_null() & (cnum != num)
    return cnum.is_not_null() & (cnum == num)


def _group_to_expr(group: ConditionGroup, available_cols: set[str]) -> pl.Expr:
    exprs: list[pl.Expr] = [_rule_to_expr(r, available_cols) for r in group.rules]
    for sub in group.groups:
        exprs.append(_group_to_expr(sub, available_cols))
    if not exprs:
        return pl.lit(True)
    combined = exprs[0]
    for nxt in exprs[1:]:
        combined = (combined & nxt) if group.logic == "AND" else (combined | nxt)
    return combined


def _collect_reason_labels(group: ConditionGroup) -> list[ConditionRule]:
    out = list(group.rules)
    for sub in group.groups:
        out.extend(_collect_reason_labels(sub))
    return out


def condition_field_coverage(feat: pl.DataFrame, group: ConditionGroup, sort_spec: SortSpec) -> dict[str, int]:
    fields = {rule.field for rule in _collect_reason_labels(group)} | {sort_spec.field}
    coverage = {}
    for field in sorted(fields):
        coverage[field] = feat.height - feat[field].null_count() if field in feat.columns else 0
    return coverage


def _format_rule_reason(rule: ConditionRule, row: dict[str, Any]) -> str:
    meta = FIELD_MAP.get(rule.field)
    label = meta.label if meta else rule.field
    unit = meta.unit if meta else ""
    actual = row.get(rule.field)
    if meta and meta.value_type == "bool":
        return f"{label}: {'是' if actual else '否'}"
    if isinstance(actual, float):
        return f"{label} {actual:.2f}{unit} ({rule.op} {rule.value}{unit})"
    return f"{label} {rule.op} {rule.value}{unit}"


def evaluate_condition_strategy(
    ctx: MarketContext,
    condition_group: ConditionGroup,
    sort_spec: SortSpec | None = None,
    max_candidates: int = 50,
) -> list[Candidate]:
    """Run stateless vectorized condition screening strictly up to ctx.as_of_date."""
    feat = ctx.features_frame()
    if feat.is_empty():
        return []

    avail_cols = set(feat.columns)
    expr = _group_to_expr(condition_group, avail_cols)
    matched = feat.filter(expr)
    if matched.is_empty():
        return []

    ss = sort_spec or SortSpec()
    sort_field = ss.field if ss.field in avail_cols else "change_pct"
    descending = ss.direction != "asc"
    matched = matched.sort(sort_field, descending=descending, nulls_last=True).head(max(1, min(200, max_candidates)))

    all_rules = _collect_reason_labels(condition_group)
    reason_columns = [f"_matched_rule_{idx}" for idx in range(len(all_rules))]
    matched = matched.with_columns([
        _rule_to_expr(rule, avail_cols).alias(name) for rule, name in zip(all_rules, reason_columns, strict=True)
    ])
    rows = list(matched.iter_rows(named=True))
    n = len(rows)
    candidates: list[Candidate] = []
    for idx, row in enumerate(rows, start=1):
        raw_score = row.get(sort_field)
        try:
            score = float(raw_score) if raw_score is not None else float(n - idx + 1)
        except (TypeError, ValueError):
            score = float(n - idx + 1)
        reasons = [
            _format_rule_reason(rule, row)
            for rule, name in zip(all_rules, reason_columns, strict=True) if row[name] is True
        ][:5]
        metrics = {
            "return_5d": row.get("return_5d"),
            "return_20d": row.get("return_20d"),
            "volume_ratio_5d": row.get("volume_ratio_5d"),
            "turnover_rate": row.get("turnover_rate"),
            "amount_yi": row.get("amount_yi"),
            "rsi14": row.get("rsi14"),
            "macd_hist": row.get("macd_hist"),
            "lhb_5d_inst_net_yi": row.get("lhb_5d_inst_net_yi"),
        }
        candidates.append(
            Candidate(
                ts_code=str(row["ts_code"]),
                name=str(row.get("name") or row["ts_code"]),
                board=str(row.get("board") or "MAIN"),
                industry=str(row.get("industry") or ""),
                close=round(float(row.get("close") or 0.0), 2),
                change_pct=round(float(row.get("change_pct") or 0.0), 2),
                score=round(score, 4),
                rank=idx,
                weight=round(1.0 / n, 4),
                matched_reasons=reasons,
                metrics=metrics,
            )
        )
    return candidates


_SAFE_BUILTINS: dict[str, Any] = {
    "abs": abs,
    "all": all,
    "any": any,
    "bool": bool,
    "dict": dict,
    "enumerate": enumerate,
    "filter": filter,
    "float": float,
    "int": int,
    "isinstance": isinstance,
    "len": len,
    "list": list,
    "map": map,
    "max": max,
    "min": min,
    "range": range,
    "round": round,
    "set": set,
    "sorted": sorted,
    "str": str,
    "sum": sum,
    "tuple": tuple,
    "zip": zip,
}


def execute_python_select(
    ctx: MarketContext,
    python_code: str,
    max_candidates: int = 50,
) -> list[Candidate]:
    """Compile and execute a validated stateless `def select(ctx)` script against a point-in-time MarketContext."""
    report = validate_strategy("python", None, python_code)
    if report.errors:
        raise ValueError("；".join(report.errors))

    namespace: dict[str, Any] = {
        "__builtins__": _SAFE_BUILTINS,
        "pl": pl,
        "Candidate": Candidate,
    }
    exec(compile(python_code, "<user_strategy>", "exec"), namespace, namespace)  # noqa: S102
    select_fn = namespace.get("select")
    if not callable(select_fn):
        raise ValueError("策略脚本未定义可调用函数 select(ctx)")

    raw_items = select_fn(ctx)
    if not isinstance(raw_items, list):
        raise ValueError("select(ctx) 必须返回 list[Candidate | dict]")

    if not raw_items:
        return []

    parsed_items: list[tuple[str, dict[str, Any]]] = []
    seen: set[str] = set()
    for item in raw_items:
        if isinstance(item, Candidate):
            raw_dict = item.model_dump()
        elif isinstance(item, dict):
            raw_dict = dict(item)
        else:
            continue
        raw_code = str(raw_dict.get("ts_code") or "").strip()
        if not raw_code:
            continue
        try:
            canon = normalize_ts_code(raw_code)
        except ValueError:
            continue
        if canon in seen:
            continue
        seen.add(canon)
        parsed_items.append((canon, raw_dict))

    if not parsed_items:
        return []

    feat = ctx.features_frame()
    feat_map: dict[str, dict[str, Any]] = {}
    if not feat.is_empty():
        meta_cols = [c for c in ("ts_code", "name", "board", "industry", "close", "change_pct") if c in feat.columns]
        sub_feat = feat.filter(pl.col("ts_code").is_in(list(seen))).select(meta_cols)
        for r in sub_feat.iter_rows(named=True):
            feat_map[str(r["ts_code"])] = r

    normalized: list[Candidate] = []
    for canon, raw_dict in parsed_items:
        meta = feat_map.get(canon, {})
        reasons = raw_dict.get("matched_reasons")
        if not isinstance(reasons, list):
            reasons = ["自定义脚本命中"]
        normalized.append(
            Candidate(
                ts_code=canon,
                name=str(raw_dict.get("name") or meta.get("name") or canon),
                board=str(raw_dict.get("board") or meta.get("board") or "MAIN"),
                industry=str(raw_dict.get("industry") or meta.get("industry") or ""),
                close=round(float(raw_dict.get("close") if raw_dict.get("close") is not None else (meta.get("close") or 0.0)), 2),
                change_pct=round(float(raw_dict.get("change_pct") if raw_dict.get("change_pct") is not None else (meta.get("change_pct") or 0.0)), 2),
                score=round(float(raw_dict.get("score") or 0.0), 4),
                rank=1,
                weight=float(raw_dict.get("weight") or 0.0),
                matched_reasons=[str(x) for x in reasons[:6]],
                metrics=raw_dict.get("metrics") if isinstance(raw_dict.get("metrics"), dict) else {},
            )
        )

    normalized.sort(key=lambda c: c.score, reverse=True)
    normalized = normalized[: max(1, min(200, max_candidates))]
    n = len(normalized)
    if n > 0:
        has_weights = sum(max(0.0, c.weight) for c in normalized) > 0
        total_w = sum(max(0.0, c.weight) for c in normalized) if has_weights else float(n)
        for idx, c in enumerate(normalized, start=1):
            c.rank = idx
            c.weight = round((max(0.0, c.weight) / total_w) if has_weights else (1.0 / n), 4)
    return normalized

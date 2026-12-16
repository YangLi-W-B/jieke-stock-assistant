from __future__ import annotations

import ast
import asyncio
import json
import logging
import re
import time
import uuid
from datetime import datetime
from typing import Any, Optional

from app.ai.llm_gateway import LlmUnavailableError
from app.ai.prompt_builder import RuntimeContext
from app.ai.runner import AgentRunner, CancellationToken
from app.core.calendar import SHANGHAI_TZ, TradingCalendar
from app.core.rules import normalize_ts_code
from app.market.aggregator import MarketAggregator
from app.market.lhb_service import LhbService
from app.market.notifier import NotifierService
from app.market.watchlist_service import WatchlistService
from app.quant.screener_service import ScreenerService
from app.quant.subprocess_runner import SubprocessRunner
from app.storage.duckdb_store import DuckDBWarehouse
from app.storage.sqlite import SQLiteStore
from app.workflow.dag import validate_workflow_graph
from app.workflow.models import (
    NodeExecutionState,
    WorkflowEdge,
    WorkflowGraph,
    WorkflowNode,
    WorkflowRunRecord,
)
from app.workflow.store import WorkflowStore
from app.ws.hub import WebSocketHub

logger = logging.getLogger(__name__)
_TEMPLATE_VAR_RE = re.compile(r"\{\{\s*([A-Za-z0-9_.-]+)\s*\}\}")
_RUN_ID_RE = re.compile(r"^[A-Za-z0-9_-]{1,64}$")


def _resolve_path(path: str, context: dict[str, Any]) -> Any:
    parts = path.split(".")
    cur: Any = context
    for part in parts:
        if part.startswith("_"):
            raise ValueError(f"禁止访问私有属性：{part}")
        if isinstance(cur, dict):
            cur = cur.get(part)
        else:
            return None
        if cur is None:
            return None
    return cur


def render_template(template: str, context: dict[str, Any]) -> str:
    """Safely interpolate {{node_id.field}} placeholders against upstream outputs."""
    if not template:
        return ""

    def _sub(match: re.Match[str]) -> str:
        key = match.group(1)
        val = _resolve_path(key, context)
        if val is None:
            return ""
        if isinstance(val, (dict, list)):
            return json.dumps(val, ensure_ascii=False)
        return str(val)

    return _TEMPLATE_VAR_RE.sub(_sub, template)


def evaluate_condition(expression: str, context: dict[str, Any]) -> bool:
    """Safely evaluate boolean condition expressions over dot-paths without eval()."""
    expr = (expression or "").strip()
    if not expr:
        return True
    try:
        tree = ast.parse(expr, mode="eval")
    except SyntaxError as exc:
        raise ValueError(f"条件表达式语法无效：{exc.msg}") from exc

    def _eval(node: ast.AST) -> Any:
        if isinstance(node, ast.Expression):
            return _eval(node.body)
        if isinstance(node, ast.Constant):
            if isinstance(node.value, (int, float, str, bool)) or node.value is None:
                return node.value
            raise ValueError("不支持的常量类型")
        if isinstance(node, ast.Name):
            if node.id.startswith("_"):
                raise ValueError(f"禁止访问标识符：{node.id}")
            if node.id == "true":
                return True
            if node.id == "false":
                return False
            return context.get(node.id)
        if isinstance(node, ast.Attribute):
            if node.attr.startswith("_"):
                raise ValueError(f"禁止访问私有属性：{node.attr}")
            parent = _eval(node.value)
            if isinstance(parent, dict):
                return parent.get(node.attr)
            return None
        if isinstance(node, ast.Subscript):
            parent = _eval(node.value)
            key = _eval(node.slice)
            if isinstance(parent, dict):
                return parent.get(key)
            if isinstance(parent, list) and isinstance(key, int) and -len(parent) <= key < len(parent):
                return parent[key]
            return None
        if isinstance(node, (ast.List, ast.Tuple)):
            return [_eval(el) for el in node.elts]
        if isinstance(node, ast.UnaryOp):
            if isinstance(node.op, ast.Not):
                return not bool(_eval(node.operand))
            if isinstance(node.op, ast.USub):
                return -float(_eval(node.operand))
            raise ValueError("不支持的一元运算符")
        if isinstance(node, ast.BoolOp):
            if isinstance(node.op, ast.And):
                return all(bool(_eval(v)) for v in node.values)
            if isinstance(node.op, ast.Or):
                return any(bool(_eval(v)) for v in node.values)
            raise ValueError("不支持的逻辑运算符")
        if isinstance(node, ast.Compare):
            left = _eval(node.left)
            for op, comp in zip(node.ops, node.comparators):
                right = _eval(comp)
                if isinstance(op, ast.Eq):
                    ok = left == right
                elif isinstance(op, ast.NotEq):
                    ok = left != right
                elif isinstance(op, ast.Lt):
                    ok = left is not None and right is not None and left < right
                elif isinstance(op, ast.LtE):
                    ok = left is not None and right is not None and left <= right
                elif isinstance(op, ast.Gt):
                    ok = left is not None and right is not None and left > right
                elif isinstance(op, ast.GtE):
                    ok = left is not None and right is not None and left >= right
                elif isinstance(op, ast.In):
                    ok = (left in right) if right is not None else False
                elif isinstance(op, ast.NotIn):
                    ok = (left not in right) if right is not None else True
                else:
                    raise ValueError("不支持的比较运算符")
                if not ok:
                    return False
                left = right
            return True
        raise ValueError(f"条件表达式包含不允许的语法结构：{type(node).__name__}")

    return bool(_eval(tree))


class WorkflowEngine:
    """Async topological DAG workflow executor with parallel layers, debate shared snapshots, WS streaming, and cancel."""

    def __init__(
        self,
        *,
        store: WorkflowStore,
        sqlite: SQLiteStore,
        warehouse: DuckDBWarehouse,
        aggregator: MarketAggregator,
        lhb: LhbService,
        watchlist: WatchlistService,
        screener: ScreenerService,
        agent_runner: AgentRunner,
        subprocess_runner: SubprocessRunner,
        notifier: NotifierService,
        ws_hub: WebSocketHub,
        calendar: TradingCalendar,
    ) -> None:
        self.store = store
        self.sqlite = sqlite
        self.warehouse = warehouse
        self.aggregator = aggregator
        self.lhb = lhb
        self.watchlist = watchlist
        self.screener = screener
        self.agent_runner = agent_runner
        self.subprocess_runner = subprocess_runner
        self.notifier = notifier
        self.ws_hub = ws_hub
        self.calendar = calendar
        self._tasks: dict[str, asyncio.Task[None]] = {}
        self._cancel_tokens: dict[str, CancellationToken] = {}

    async def submit_run(
        self,
        workflow_id: str,
        *,
        trigger_input: Optional[dict[str, Any]] = None,
        trigger_source: str = "manual",
        run_id: Optional[str] = None,
        wait: bool = False,
    ) -> WorkflowRunRecord:
        if run_id is not None:
            clean_rid = run_id.strip()
            if not _RUN_ID_RE.match(clean_rid):
                raise ValueError("非法的 run_id 格式：仅允许 1–64 位字母、数字、下划线或连字符")
            if await self.store.get_run(clean_rid) is not None:
                raise ValueError(f"工作流 run_id 已存在：{clean_rid}")
            run_id = clean_rid

        wf = await self.store.get_workflow(workflow_id)
        if wf is None:
            raise ValueError(f"工作流不存在：{workflow_id}")

        layers = validate_workflow_graph(wf.graph)
        init_states = {
            n.id: NodeExecutionState(node_id=n.id, node_type=n.type, label=n.label, status="IDLE")
            for n in wf.graph.nodes
        }
        rec = await self.store.create_run(
            run_id=run_id,
            workflow_id=wf.workflow_id,
            workflow_name=wf.name,
            trigger_source=trigger_source,
            trigger_input=trigger_input or {},
            node_states=init_states,
        )
        rid = rec.run_id
        token = CancellationToken()
        self._cancel_tokens[rid] = token

        task = asyncio.create_task(
            self._execute_workflow(rid, wf.workflow_id, wf.name, wf.graph, layers, trigger_input or {}, token)
        )
        self._tasks[rid] = task
        task.add_done_callback(lambda _t, _rid=rid: self._cleanup(_rid))

        if wait:
            await task
            latest = await self.store.get_run(rid)
            return latest or rec
        return rec

    def _cleanup(self, run_id: str) -> None:
        self._tasks.pop(run_id, None)
        self._cancel_tokens.pop(run_id, None)

    def cancel_run(self, run_id: Optional[str] = None) -> bool:
        if run_id:
            tok = self._cancel_tokens.get(run_id)
            if tok is not None:
                tok.cancel()
                self.subprocess_runner.cancel(run_id)
                return True
            return False
        cancelled = False
        for rid, tok in list(self._cancel_tokens.items()):
            tok.cancel()
            self.subprocess_runner.cancel(rid)
            cancelled = True
        return cancelled

    async def shutdown(self) -> None:
        self.cancel_run(None)
        tasks = list(self._tasks.values())
        if tasks:
            await asyncio.gather(*tasks, return_exceptions=True)

    async def _broadcast(self, msg_type: str, payload: dict[str, Any]) -> None:
        await self.ws_hub.broadcast("workflow.progress", msg_type, payload)

    async def _execute_workflow(
        self,
        run_id: str,
        workflow_id: str,
        workflow_name: str,
        graph: WorkflowGraph,
        layers: list[list[str]],
        trigger_input: dict[str, Any],
        token: CancellationToken,
    ) -> None:
        node_map: dict[str, WorkflowNode] = {n.id: n for n in graph.nodes}
        incoming: dict[str, list[WorkflowEdge]] = {n.id: [] for n in graph.nodes}
        for e in graph.edges:
            incoming[e.target].append(e)

        node_states: dict[str, NodeExecutionState] = {
            n.id: NodeExecutionState(node_id=n.id, node_type=n.type, label=n.label, status="IDLE")
            for n in graph.nodes
        }
        # Execution context indexed by node_id: {output: str, ...structured keys}
        ctx_data: dict[str, dict[str, Any]] = {"trigger": dict(trigger_input)}
        active_edges: set[str] = set()
        archived_report_id: Optional[str] = None
        last_output_text = ""

        try:
            await self.store.update_run(run_id, status="RUNNING", node_states=node_states)
            await self._broadcast("started", {"run_id": run_id, "workflow_id": workflow_id, "status": "RUNNING"})

            for layer in layers:
                if token.is_cancelled:
                    await self._finalize_cancelled(run_id, node_states)
                    return

                # Determine which nodes in this layer should run vs skip
                to_run: list[WorkflowNode] = []
                for nid in layer:
                    node = node_map[nid]
                    in_edges = incoming[nid]
                    cond_in_edges = [e for e in in_edges if node_map[e.source].type == "condition"]
                    should_skip = False
                    if in_edges:
                        if cond_in_edges:
                            # If gated by condition edge(s), at least one incoming condition edge must be active
                            if not any(e.id in active_edges for e in cond_in_edges):
                                should_skip = True
                        elif not any(e.id in active_edges for e in in_edges):
                            should_skip = True
                    if should_skip:
                        node_states[nid].status = "SKIPPED"
                        node_states[nid].finished_at = datetime.now(SHANGHAI_TZ).isoformat()
                        await self._broadcast(
                            "node_update",
                            {"run_id": run_id, "node_id": nid, "status": "SKIPPED"},
                        )
                    else:
                        to_run.append(node)

                if not to_run:
                    continue

                async def _run_one(node: WorkflowNode) -> tuple[str, Optional[dict[str, Any]], Optional[str]]:
                    nonlocal archived_report_id, last_output_text
                    st = node_states[node.id]
                    st.status = "RUNNING"
                    st.started_at = datetime.now(SHANGHAI_TZ).isoformat()
                    t0 = time.perf_counter()
                    await self._broadcast(
                        "node_update",
                        {"run_id": run_id, "node_id": node.id, "status": "RUNNING", "label": node.label},
                    )

                    timeout_s = max(5.0, min(300.0, float(node.config.get("timeout_seconds") or 90.0)))
                    retries = max(0, min(2, int(node.config.get("retry_count") or 0)))
                    last_err = ""

                    for attempt in range(retries + 1):
                        if token.is_cancelled:
                            st.status = "CANCELLED"
                            return (node.id, None, "CANCELLED")
                        try:
                            out = await asyncio.wait_for(
                                self._exec_node(
                                    run_id=run_id,
                                    workflow_id=workflow_id,
                                    workflow_name=workflow_name,
                                    node=node,
                                    incoming_edges=incoming[node.id],
                                    active_edges=active_edges,
                                    ctx_data=ctx_data,
                                    trigger_input=trigger_input,
                                    token=token,
                                ),
                                timeout=timeout_s,
                            )
                            if token.is_cancelled:
                                st.status = "CANCELLED"
                                return (node.id, None, "CANCELLED")
                            st.status = "COMPLETED"
                            st.finished_at = datetime.now(SHANGHAI_TZ).isoformat()
                            st.duration_ms = int((time.perf_counter() - t0) * 1000)
                            st.output_text = str(out.get("output") or "")
                            st.output_data = {k: v for k, v in out.items() if k != "output"}
                            if out.get("report_id"):
                                archived_report_id = str(out["report_id"])
                            if st.output_text:
                                last_output_text = st.output_text
                            await self._broadcast(
                                "node_update",
                                {
                                    "run_id": run_id,
                                    "node_id": node.id,
                                    "status": "COMPLETED",
                                    "duration_ms": st.duration_ms,
                                    "output_preview": st.output_text[:200],
                                },
                            )
                            return (node.id, out, None)
                        except asyncio.TimeoutError:
                            last_err = f"节点执行超时（>{timeout_s:.0f}s）"
                        except Exception as exc:
                            last_err = f"{type(exc).__name__}: {exc}"
                        if attempt < retries and not token.is_cancelled:
                            await asyncio.sleep(0.3)

                    st.status = "FAILED"
                    st.finished_at = datetime.now(SHANGHAI_TZ).isoformat()
                    st.duration_ms = int((time.perf_counter() - t0) * 1000)
                    st.error = last_err
                    await self._broadcast(
                        "node_update",
                        {"run_id": run_id, "node_id": node.id, "status": "FAILED", "error": last_err},
                    )
                    return (node.id, None, last_err)

                results = await asyncio.gather(*(_run_one(n) for n in to_run))
                if token.is_cancelled:
                    await self._finalize_cancelled(run_id, node_states)
                    return

                failed_msgs: list[str] = []
                for nid, out, err in results:
                    if err == "CANCELLED":
                        await self._finalize_cancelled(run_id, node_states)
                        return
                    if err is not None:
                        failed_msgs.append(f"{node_map[nid].label}: {err}")
                        continue
                    assert out is not None
                    ctx_data[nid] = out
                    # Mark outgoing edges active based on node type (condition filters by true/false handle)
                    node = node_map[nid]
                    out_edges = [e for e in graph.edges if e.source == nid]
                    if node.type == "condition":
                        cond_bool = bool(out.get("result"))
                        for e in out_edges:
                            handle = (e.source_handle or "").strip().lower()
                            if handle in ("true", "yes", "1"):
                                if cond_bool:
                                    active_edges.add(e.id)
                            elif handle in ("false", "no", "0"):
                                if not cond_bool:
                                    active_edges.add(e.id)
                            else:
                                if cond_bool:
                                    active_edges.add(e.id)
                    else:
                        for e in out_edges:
                            active_edges.add(e.id)

                await self.store.update_run(run_id, node_states=node_states)
                if failed_msgs:
                    err_summary = "；".join(failed_msgs)
                    await self.store.update_run(
                        run_id,
                        status="FAILED",
                        node_states=node_states,
                        final_output=last_output_text,
                        report_id=archived_report_id,
                        error=err_summary,
                        completed=True,
                    )
                    await self._broadcast("failed", {"run_id": run_id, "status": "FAILED", "error": err_summary})
                    return

            await self.store.update_run(
                run_id,
                status="COMPLETED",
                node_states=node_states,
                final_output=last_output_text,
                report_id=archived_report_id,
                completed=True,
            )
            await self._broadcast(
                "completed",
                {
                    "run_id": run_id,
                    "status": "COMPLETED",
                    "report_id": archived_report_id,
                    "final_output_preview": last_output_text[:300],
                },
            )
        except Exception as exc:
            logger.exception("Workflow run %s failed unexpectedly", run_id)
            err = f"{type(exc).__name__}: {exc}"
            await self.store.update_run(
                run_id,
                status="FAILED",
                node_states=node_states,
                error=err,
                completed=True,
            )
            await self._broadcast("failed", {"run_id": run_id, "status": "FAILED", "error": err})

    async def _finalize_cancelled(self, run_id: str, node_states: dict[str, NodeExecutionState]) -> None:
        await self.store.update_run(
            run_id,
            status="CANCELLED",
            node_states=node_states,
            error="工作流已由用户中止",
            completed=True,
        )
        await self._broadcast("cancelled", {"run_id": run_id, "status": "CANCELLED"})

    async def _exec_node(
        self,
        *,
        run_id: str,
        workflow_id: str,
        workflow_name: str,
        node: WorkflowNode,
        incoming_edges: list[WorkflowEdge],
        active_edges: set[str],
        ctx_data: dict[str, dict[str, Any]],
        trigger_input: dict[str, Any],
        token: CancellationToken,
    ) -> dict[str, Any]:
        cfg = node.config or {}

        if node.type == "trigger":
            ts_code = str(trigger_input.get("ts_code") or cfg.get("default_ts_code") or "").strip()
            note = str(trigger_input.get("note") or cfg.get("default_note") or "").strip()
            now_str = datetime.now(SHANGHAI_TZ).strftime("%Y-%m-%d %H:%M")
            return {
                "ts_code": ts_code,
                "note": note,
                "triggered_at": now_str,
                "output": f"触发时间 {now_str}" + (f" · 标的 {ts_code}" if ts_code else "") + (f" · {note}" if note else ""),
            }

        if node.type == "data_fetch":
            return await self._exec_data_fetch(cfg, trigger_input, ctx_data)

        if node.type == "screener":
            sid = str(cfg.get("strategy_id") or "preset_vol_breakout_20d")
            res = await self.screener.run_strategy(strategy_id=sid, cancel_event=token.event)
            top = res.candidates[:15]
            lines = [f"策略「{res.strategy_name}」（评估日 {res.as_of_date}）共命中 {len(res.candidates)} 只候选股："]
            for c in top[:10]:
                lines.append(f"- {c.name}({c.ts_code}) 收盘 {c.close:.2f} ({c.change_pct:+.2f}%) · {' / '.join(c.matched_reasons[:2])}")
            return {
                "strategy_id": sid,
                "strategy_name": res.strategy_name,
                "as_of_date": res.as_of_date.isoformat(),
                "candidate_count": len(res.candidates),
                "candidates": [c.model_dump(mode="json") for c in top],
                "codes": [c.ts_code for c in top],
                "output": "\n".join(lines),
            }

        if node.type == "condition":
            expr = str(cfg.get("expression") or "True")
            res_bool = evaluate_condition(expr, ctx_data)
            return {
                "expression": expr,
                "result": res_bool,
                "output": f"条件 `{expr}` 评估结果：{'满足 (True)' if res_bool else '不满足 (False)'}",
            }

        if node.type == "transform":
            mode = str(cfg.get("mode") or "template")
            if mode == "python":
                py_code = str(cfg.get("python_code") or "")
                job_id = f"tr_{run_id}_{uuid.uuid4().hex[:6]}"
                sub = await self.subprocess_runner.run_job(
                    job_id,
                    "transform_py",
                    {"python_code": py_code, "inputs": ctx_data},
                    timeout_seconds=15.0,
                    memory_limit_mb=512,
                    cancel_event=token.event,
                )
                if not sub.ok:
                    raise RuntimeError(sub.error or "Transform Python 执行失败")
                return {
                    "output": str(sub.data.get("output") or ""),
                    "transformed": sub.data.get("data") or {},
                }
            # Default no-code template / merge_markdown mode
            tpl = str(cfg.get("template") or "").strip()
            if tpl:
                rendered = render_template(tpl, ctx_data)
            else:
                upstream_ids = [e.source for e in incoming_edges if e.id in active_edges]
                parts = [str(ctx_data.get(uid, {}).get("output") or "") for uid in upstream_ids]
                rendered = "\n\n---\n\n".join(p for p in parts if p)
            return {"output": rendered}

        if node.type == "agent":
            return await self._exec_agent_node(node, incoming_edges, active_edges, ctx_data, trigger_input, token)

        if node.type == "output_notify":
            return await self._exec_output_notify(
                run_id, workflow_id, workflow_name, cfg, incoming_edges, active_edges, ctx_data
            )

        raise ValueError(f"未知节点类型：{node.type}")

    async def _exec_data_fetch(
        self,
        cfg: dict[str, Any],
        trigger_input: dict[str, Any],
        ctx_data: dict[str, dict[str, Any]],
    ) -> dict[str, Any]:
        datasets = list(cfg.get("datasets") or ["market_overview"])
        result: dict[str, Any] = {}
        sections: list[str] = []

        if "market_overview" in datasets:
            env = await self.aggregator.get_market_overview()
            ov = env.data
            breadth = getattr(ov, "breadth_status", None)
            amount = getattr(ov, "amount_status", None)
            pool = getattr(ov, "pool_status", {}).get("SEALED")
            breadth_known = not breadth or breadth.state != "missing"
            result["sentiment_score"] = ov.sentiment_score if breadth_known else None
            result["up_count"] = ov.up_count if breadth_known else None
            result["down_count"] = ov.down_count if breadth_known else None
            result["limit_up_count"] = ov.limit_up_count if not pool or pool.state != "missing" else None
            result["total_amount_yi"] = round(ov.total_amount / 1e8, 1) if not amount or amount.state != "missing" else None
            if breadth_known:
                day_text = f"{breadth.trade_date} " if breadth and breadth.trade_date else ""
                scope = "样本" if breadth and breadth.state in ("estimated", "partial") else ""
                sections.append(f"【大盘快照】{day_text}{scope}涨 {ov.up_count} / 跌 {ov.down_count}，情绪温度 {ov.sentiment_score}/100。")
            else:
                sections.append("【大盘快照】市场广度暂无数据。")

        if "sectors" in datasets:
            env = await self.aggregator.get_sectors("CONCEPT")
            top_sec = env.data[:8]
            result["top_sectors"] = [{"name": s.name, "change_pct": s.change_pct} for s in top_sec]
            sec_text = "、".join(f"{s.name}({s.change_pct:+.2f}%)" for s in top_sec[:6]) or "暂无板块数据"
            status = getattr(env, "market_status", None)
            if status and status.trade_date:
                basis = "样本估算" if status.state == "estimated" else "板块数据"
                sec_text = f"{status.trade_date} {basis} {sec_text}"
            sections.append(f"【概念板块】{sec_text}")

        if "limit_ups" in datasets:
            env = await self.aggregator.get_limit_up_ladder()
            raw_ladder = env.data
            if isinstance(raw_ladder, dict):
                items = list(raw_ladder.get("limit_ups") or [])
                max_consec = int(raw_ladder.get("max_consecutive") or 0)
            else:
                all_items = list(raw_ladder or [])
                sealed = [x for x in all_items if getattr(x, "status", "SEALED") == "SEALED"]
                items = sorted(
                    sealed,
                    key=lambda x: (-(getattr(x, "consecutive_days", None) or 0), -float(getattr(x, "change_pct", 0.0))),
                )
                max_consec = max(
                    (x.consecutive_days for x in items if getattr(x, "consecutive_days", None) is not None),
                    default=None,
                )
            pools = getattr(env, "pool_status", None) or {}
            status = pools.get("SEALED")
            count = None if status and status.state == "missing" else len(items)
            result["max_consecutive"] = max_consec
            result["limit_up_count"] = count
            top_lim = items[:8]
            lim_text = "、".join(getattr(x, "name", str(x)) for x in top_lim)
            day_text = f"{status.trade_date} " if status and status.trade_date else ""
            quality = "样本估算 " if status and status.state == "estimated" else ""
            count_text = "封板数据缺失" if count is None else f"已见 {count} 只封板"
            max_text = "连板高度未知" if max_consec is None else f"可确认最高 {max_consec} 板"
            sections.append(f"【连板梯队】{day_text}{quality}{count_text}，{max_text}。{lim_text}")

        if "lhb" in datasets:
            env = await self.lhb.get_daily(None)
            items = env.data[:8]
            result["lhb_count"] = len(env.data)
            lhb_text = "、".join(
                f"{r.name}(净买{r.net_buy / 1e4:.0f}万)" if r.net_buy is not None else f"{r.name}(净买暂无)"
                for r in items[:6]
            ) or "暂无龙虎榜数据"
            sections.append(f"【龙虎榜摘要】共 {len(env.data)} 只：{lhb_text}")

        if "watchlist" in datasets:
            wl = await self.watchlist.list_enriched()
            result["watchlist_count"] = len(wl)
            wl_text = "、".join(
                f"{x.get('name') or x.get('ts_code')}({(x.get('change_pct') or 0.0):+.2f}%)" for x in wl[:8]
            ) or "自选池为空"
            sections.append(f"【自选股状态】{wl_text}")

        if "news" in datasets:
            news = await self.warehouse.query_news(limit=8)
            result["news_count"] = len(news)
            news_text = "；".join(n.title for n in news[:5]) or "暂无最新快讯"
            sections.append(f"【最新快讯】{news_text}")

        if "stock_bundle" in datasets:
            raw_code = str(
                trigger_input.get("ts_code")
                or cfg.get("ts_code")
                or next((v.get("ts_code") for v in ctx_data.values() if isinstance(v, dict) and v.get("ts_code")), "")
                or ""
            ).strip()
            if raw_code:
                try:
                    canon = normalize_ts_code(raw_code)
                    stock = await self.warehouse.get_stock(canon)
                    bars = await self.warehouse.query_daily_bars(canon, limit=20)
                    result["ts_code"] = canon
                    last_c = bars[-1].close if bars else 0.0
                    last_chg = bars[-1].change_pct if bars else 0.0
                    sections.append(
                        f"【个股事实】{stock.name if stock else canon}({canon}) 行业:{stock.industry if stock else '--'} "
                        f"最新收盘 {last_c:.2f} ({last_chg:+.2f}%)，近 {len(bars)} 日线已就绪。"
                    )
                except ValueError:
                    sections.append(f"【个股事实】无效股票代码 {raw_code}")

        summary_text = "\n".join(sections) if sections else "前置事实快照已拉取（无新增字段）"
        result["output"] = summary_text
        return result

    async def _exec_agent_node(
        self,
        node: WorkflowNode,
        incoming_edges: list[WorkflowEdge],
        active_edges: set[str],
        ctx_data: dict[str, dict[str, Any]],
        trigger_input: dict[str, Any],
        token: CancellationToken,
    ) -> dict[str, Any]:
        cfg = node.config or {}
        agent_id = str(cfg.get("agent_id") or "chief_editor")
        agent = await self.sqlite.get_agent(agent_id)
        if agent is None:
            all_agents = await self.sqlite.list_agents()
            agent = all_agents[0] if all_agents else {
                "agent_id": agent_id,
                "name": node.label,
                "scene": "market_analysis",
                "role_prompt": "你是资深 A 股投研分析师。",
                "rubric_prompt": "",
                "tool_protocol_prompt": "",
                "falsification_prompt": "必须明确风险与证伪线。",
                "output_contract_prompt": "输出结构化 Markdown 研报。",
                "tools": [],
                "max_steps": 4,
                "timeout_seconds": 90,
                "temperature": 0.2,
            }

        # Collect immutable shared fact snapshot from upstream active nodes
        use_shared = bool(cfg.get("use_shared_snapshot", True))
        shared_parts: list[str] = []
        if use_shared:
            for nid, data in ctx_data.items():
                if nid == "trigger":
                    continue
                if isinstance(data, dict) and data.get("output"):
                    shared_parts.append(f"[{nid}]\n{data['output']}")
        shared_snapshot = "\n\n".join(shared_parts)[:8000]

        prompt_tpl = str(cfg.get("prompt_template") or "请基于上游事实快照完成深度投研分析，并明确风险与证伪线。")
        rendered_prompt = render_template(prompt_tpl, ctx_data)
        debate_rounds = max(0, min(3, int(cfg.get("debate_rounds") or 0)))

        now = datetime.now(SHANGHAI_TZ)
        active_code = str(trigger_input.get("ts_code") or "").strip() or None
        rctx = RuntimeContext(
            current_dt=now,
            market_session=self.calendar.get_session(now),
            page_title=f"工作流节点: {node.label}",
            active_stock_code=active_code,
        )

        try:
            if debate_rounds >= 1:
                # Multi-round Bull vs Bear debate strictly sharing the SAME immutable fact snapshot (zero redundant API calls!)
                transcript_lines: list[str] = []
                bull_profile = {
                    **agent,
                    "agent_id": f"{agent['agent_id']}_bull",
                    "name": "多头研究员",
                    "role_prompt": "你是 A 股多头研究员。仅基于共享事实快照论证做多逻辑、核心催化与最强承接信号，严禁编造数据。",
                    "tools": [],
                    "max_steps": 1,
                }
                bear_profile = {
                    **agent,
                    "agent_id": f"{agent['agent_id']}_bear",
                    "name": "空头风控研究员",
                    "role_prompt": "你是 A 股空头与风控研究员。仅基于共享事实快照反驳多头论点，挖掘估值泡沫、量价背离、筹码分歧与证伪红线。",
                    "tools": [],
                    "max_steps": 1,
                }
                for rnd in range(1, debate_rounds + 1):
                    if token.is_cancelled:
                        return {"output": "", "aborted": True}
                    prev_text = "\n\n".join(transcript_lines[-2:])
                    bull_in = f"【第 {rnd}/{debate_rounds} 轮·多头立论】任务：{rendered_prompt}" + (
                        f"\n\n针对上轮空头质疑回应：\n{prev_text}" if prev_text else ""
                    )
                    bull_res = await self.agent_runner.run(
                        agent=bull_profile,
                        user_input=bull_in,
                        shared_fact_snapshot=shared_snapshot,
                        runtime_ctx=rctx,
                        cancel_token=token,
                    )
                    if bull_res.status == "aborted" or token.is_cancelled:
                        return {"output": "", "aborted": True}
                    if bull_res.status == "error":
                        raise RuntimeError(bull_res.error or "多头辩论智能体执行失败")
                    transcript_lines.append(f"### 第 {rnd} 轮 · 多头观点\n{bull_res.output}")

                    bear_in = f"【第 {rnd}/{debate_rounds} 轮·空头反驳】任务：{rendered_prompt}\n\n多头刚发表的观点：\n{bull_res.output}"
                    bear_res = await self.agent_runner.run(
                        agent=bear_profile,
                        user_input=bear_in,
                        shared_fact_snapshot=shared_snapshot,
                        runtime_ctx=rctx,
                        cancel_token=token,
                    )
                    if bear_res.status == "aborted" or token.is_cancelled:
                        return {"output": "", "aborted": True}
                    if bear_res.status == "error":
                        raise RuntimeError(bear_res.error or "空头辩论智能体执行失败")
                    transcript_lines.append(f"### 第 {rnd} 轮 · 空头反驳\n{bear_res.output}")

                debate_summary = "\n\n".join(transcript_lines)
                judge_input = (
                    f"【投研主编终裁】请结合共享事实快照与以下 {debate_rounds} 轮多空辩论记录，消解分歧并给出最终结论、观察优先级与清晰证伪线。\n\n"
                    f"原始任务：{rendered_prompt}\n\n{debate_summary}"
                )
                judge_res = await self.agent_runner.run(
                    agent=agent,
                    user_input=judge_input,
                    shared_fact_snapshot=shared_snapshot,
                    runtime_ctx=rctx,
                    cancel_token=token,
                )
                if judge_res.status == "aborted" or token.is_cancelled:
                    return {"output": "", "aborted": True}
                if judge_res.status == "error":
                    raise RuntimeError(judge_res.error or "主编终裁智能体执行失败")
                return {
                    "agent_id": agent["agent_id"],
                    "debate_rounds": debate_rounds,
                    "debate_transcript": debate_summary,
                    "output": judge_res.output,
                    "steps_used": judge_res.steps_used,
                }

            res = await self.agent_runner.run(
                agent=agent,
                user_input=rendered_prompt,
                shared_fact_snapshot=shared_snapshot,
                runtime_ctx=rctx,
                cancel_token=token,
            )
            if res.status == "aborted" or token.is_cancelled:
                return {"output": "", "aborted": True}
            if res.status == "error":
                raise RuntimeError(res.error or "智能体节点执行失败")
            return {
                "agent_id": agent["agent_id"],
                "debate_rounds": 0,
                "output": res.output,
                "steps_used": res.steps_used,
            }
        except LlmUnavailableError:
            fallback = (
                f"【未配置大模型 · 确定性事实汇总】当前暂无可用 LLM 供应商（可在「系统设置 → 大模型网关」配置）。\n"
                f"以下为本节点已收集的上游真实市场事实：\n\n{shared_snapshot or rendered_prompt}"
            )
            return {
                "agent_id": agent["agent_id"],
                "debate_rounds": debate_rounds,
                "degraded_no_llm": True,
                "output": fallback,
            }

    async def _exec_output_notify(
        self,
        run_id: str,
        workflow_id: str,
        workflow_name: str,
        cfg: dict[str, Any],
        incoming_edges: list[WorkflowEdge],
        active_edges: set[str],
        ctx_data: dict[str, dict[str, Any]],
    ) -> dict[str, Any]:
        upstream_ids = [e.source for e in incoming_edges if e.id in active_edges]
        parts = [str(ctx_data.get(uid, {}).get("output") or "") for uid in upstream_ids]
        content = "\n\n---\n\n".join(p for p in parts if p).strip() or "工作流已完成，无文本输出。"
        title_tpl = str(cfg.get("title_template") or f"{workflow_name} 研报")
        title = render_template(title_tpl, ctx_data).strip() or workflow_name
        category = str(cfg.get("category") or "research")

        # Gather related stock codes from upstream screener/data_fetch/trigger nodes
        related_codes: list[str] = []
        for data in ctx_data.values():
            if not isinstance(data, dict):
                continue
            for c in data.get("codes") or []:
                if isinstance(c, str) and c not in related_codes:
                    related_codes.append(c)
            if isinstance(data.get("ts_code"), str) and data["ts_code"] and data["ts_code"] not in related_codes:
                related_codes.append(data["ts_code"])

        report_id: Optional[str] = None
        if bool(cfg.get("archive_report", True)):
            rep = await self.store.create_report(
                workflow_id=workflow_id,
                run_id=run_id,
                title=title,
                category=category,
                summary=content[:260],
                content_markdown=content,
                related_codes=related_codes[:20],
            )
            report_id = rep.report_id

        added_watchlist: list[str] = []
        if bool(cfg.get("add_to_watchlist", False)) and related_codes:
            group_name = str(cfg.get("watchlist_group") or "核心主线")
            top_n = max(1, min(10, int(cfg.get("watchlist_top_n") or 3)))
            for code in related_codes[:top_n]:
                try:
                    await self.watchlist.add(code, group_name=group_name, note=f"工作流自动沉淀：{title}", tags=["AI工作流"])
                    added_watchlist.append(code)
                except Exception:
                    pass

        notify_results: list[dict[str, Any]] = []
        if bool(cfg.get("notify_external", False)):
            notify_results = await self.notifier.dispatch_message(title, content[:1200])

        await self.ws_hub.broadcast(
            "workflow.progress",
            "report_archived",
            {"run_id": run_id, "report_id": report_id, "title": title, "related_codes": related_codes[:10]},
        )

        return {
            "title": title,
            "report_id": report_id,
            "related_codes": related_codes[:20],
            "added_watchlist": added_watchlist,
            "notify_results": notify_results,
            "output": content,
        }

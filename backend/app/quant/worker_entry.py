from __future__ import annotations

import json
import os
import sys
import time
import traceback
from pathlib import Path
from typing import Any


def _emit(msg: dict[str, Any]) -> None:
    sys.stdout.write(json.dumps(msg, ensure_ascii=False) + "\n")
    sys.stdout.flush()


def _handle_echo_test(payload: dict[str, Any]) -> dict[str, Any]:
    action = str(payload.get("action") or "inspect_env")
    if action == "sleep":
        secs = float(payload.get("seconds") or 1.0)
        end = time.monotonic() + secs
        while time.monotonic() < end:
            time.sleep(0.05)
        return {"slept": secs}
    return {"env_keys": sorted(os.environ.keys())}


def _handle_screener_py(slice_dir: Path, payload: dict[str, Any]) -> dict[str, Any]:
    from datetime import date

    from app.quant.market_context import MarketContext
    from app.quant.screener_engine import execute_python_select

    as_of = date.fromisoformat(str(payload["as_of_date"]))
    python_code = str(payload.get("python_code") or "")
    max_candidates = int(payload.get("max_candidates") or 50)
    ctx = MarketContext(
        slice_dir, as_of_date=as_of, include_current_snapshots=bool(payload.get("include_current_snapshots", True)),
    )
    feat = ctx.features_frame()
    candidates = execute_python_select(ctx, python_code, max_candidates=max_candidates)
    return {
        "total_scanned": int(feat.height) if not feat.is_empty() else 0,
        "daily_bar_date": feat["trade_date"].max().isoformat() if not feat.is_empty() else None,
        "candidates": [c.model_dump(mode="json") for c in candidates],
    }


def _handle_backtest(slice_dir: Path, payload: dict[str, Any]) -> dict[str, Any]:
    from app.quant.backtest_engine import run_backtest_from_slices
    from app.quant.models import BacktestConfig

    strategy = payload.get("strategy") or {}
    config = BacktestConfig.model_validate(payload["config"])

    def _on_progress(step: int, total: int, trade_date_str: str) -> None:
        pct = round((step / max(1, total)) * 92.0 + 6.0, 1)
        _emit({"type": "progress", "step": step, "total": total, "pct": pct, "trade_date": trade_date_str})

    return run_backtest_from_slices(slice_dir, strategy, config, progress_cb=_on_progress)


def _handle_transform_py(payload: dict[str, Any]) -> dict[str, Any]:
    import ast

    code = str(payload.get("python_code") or "").strip()
    inputs = payload.get("inputs") or {}
    if not code:
        raise ValueError("Transform Python 脚本不能为空")
    tree = ast.parse(code)
    banned_imports = {
        "os", "sys", "subprocess", "socket", "ctypes", "shutil", "pathlib", "duckdb",
        "sqlite3", "http", "urllib", "httpx", "requests", "importlib", "multiprocessing",
    }
    banned_calls = {"eval", "exec", "compile", "__import__", "open"}
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                if alias.name.split(".")[0] in banned_imports:
                    raise ValueError(f"禁止导入受限模块：{alias.name}")
        elif isinstance(node, ast.ImportFrom) and node.module:
            if node.module.split(".")[0] in banned_imports:
                raise ValueError(f"禁止导入受限模块：{node.module}")
        elif isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id in banned_calls:
            raise ValueError(f"禁止调用危险函数：{node.func.id}")

    safe_builtins = {
        "abs": abs, "all": all, "any": any, "bool": bool, "dict": dict, "enumerate": enumerate,
        "filter": filter, "float": float, "int": int, "isinstance": isinstance, "len": len,
        "list": list, "map": map, "max": max, "min": min, "range": range, "round": round,
        "set": set, "sorted": sorted, "str": str, "sum": sum, "tuple": tuple, "zip": zip,
    }
    ns: dict[str, Any] = {"__builtins__": safe_builtins}
    exec(compile(code, "<workflow_transform>", "exec"), ns, ns)  # noqa: S102
    fn = ns.get("transform")
    if not callable(fn):
        raise ValueError("Transform 脚本必须定义 def transform(inputs) -> dict | str")
    out = fn(inputs)
    if isinstance(out, dict):
        text = str(out["output"]) if "output" in out else json.dumps(out, ensure_ascii=False)
        return {"output": text, "data": out}
    return {"output": str(out), "data": {"output": str(out)}}


def main() -> int:
    if len(sys.argv) < 2:
        sys.stderr.write("Missing job file path\n")
        return 2

    job_path = Path(sys.argv[1])
    spec = json.loads(job_path.read_text(encoding="utf-8"))
    mode = str(spec["mode"])
    slice_dir = Path(spec["slice_dir"])
    result_file = Path(spec["result_file"])
    payload = spec.get("payload") or {}

    try:
        if mode == "echo_test":
            data = _handle_echo_test(payload)
        elif mode == "screener_py":
            data = _handle_screener_py(slice_dir, payload)
        elif mode == "backtest":
            data = _handle_backtest(slice_dir, payload)
        elif mode == "transform_py":
            data = _handle_transform_py(payload)
        else:
            raise ValueError(f"Unknown worker mode: {mode}")

        result_file.write_text(json.dumps({"ok": True, "data": data}, ensure_ascii=False), encoding="utf-8")
        _emit({"type": "done", "ok": True})
        return 0
    except Exception as exc:
        err = f"{type(exc).__name__}: {exc}"
        tb = traceback.format_exc()
        result_file.write_text(
            json.dumps({"ok": False, "error": err, "traceback": tb[-1200:]}, ensure_ascii=False),
            encoding="utf-8",
        )
        _emit({"type": "done", "ok": False, "error": err})
        return 1


if __name__ == "__main__":
    raise SystemExit(main())

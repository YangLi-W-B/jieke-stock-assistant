from __future__ import annotations

import asyncio
import ctypes
import json
import logging
import os
import shutil
import signal
import subprocess
import sys
import time
import uuid
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Literal, Optional

logger = logging.getLogger(__name__)

JobMode = Literal["echo_test", "screener_py", "backtest", "transform_py"]
ProgressCallback = Callable[[dict[str, Any]], Awaitable[None]]

_BACKEND_ROOT = Path(__file__).resolve().parents[2]
_ENV_ALLOWLIST = {
    "PATH",
    "SYSTEMROOT",
    "WINDIR",
    "COMSPEC",
    "PATHEXT",
    "PROCESSOR_ARCHITECTURE",
    "PROCESSOR_ARCHITEW6432",
    "TEMP",
    "TMP",
    "HOME",
    "USERPROFILE",
    "LANG",
    "LC_ALL",
    "TZ",
    "PYTHONIOENCODING",
    "PYTHONUTF8",
}


@dataclass
class SubprocessResult:
    ok: bool
    data: dict[str, Any] = field(default_factory=dict)
    error: Optional[str] = None
    exit_code: int = 0
    timed_out: bool = False
    cancelled: bool = False
    duration_ms: int = 0


def _attach_windows_job(pid: int, memory_limit_mb: int) -> Optional[int]:
    """Attach child process to a Win32 Job Object with kill-on-close and memory limit."""
    if os.name != "nt" or pid <= 0:
        return None
    try:
        from ctypes import wintypes

        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)

        class _IO_COUNTERS(ctypes.Structure):
            _fields_ = [
                ("ReadOperationCount", ctypes.c_uint64),
                ("WriteOperationCount", ctypes.c_uint64),
                ("OtherOperationCount", ctypes.c_uint64),
                ("ReadTransferCount", ctypes.c_uint64),
                ("WriteTransferCount", ctypes.c_uint64),
                ("OtherTransferCount", ctypes.c_uint64),
            ]

        class _JOBOBJECT_BASIC_LIMIT_INFORMATION(ctypes.Structure):
            _fields_ = [
                ("PerProcessUserTimeLimit", ctypes.c_int64),
                ("PerJobUserTimeLimit", ctypes.c_int64),
                ("LimitFlags", wintypes.DWORD),
                ("MinimumWorkingSetSize", ctypes.c_size_t),
                ("MaximumWorkingSetSize", ctypes.c_size_t),
                ("ActiveProcessLimit", wintypes.DWORD),
                ("Affinity", ctypes.c_size_t),
                ("PriorityClass", wintypes.DWORD),
                ("SchedulingClass", wintypes.DWORD),
            ]

        class _JOBOBJECT_EXTENDED_LIMIT_INFORMATION(ctypes.Structure):
            _fields_ = [
                ("BasicLimitInformation", _JOBOBJECT_BASIC_LIMIT_INFORMATION),
                ("IoInfo", _IO_COUNTERS),
                ("ProcessMemoryLimit", ctypes.c_size_t),
                ("JobMemoryLimit", ctypes.c_size_t),
                ("PeakProcessMemoryUsed", ctypes.c_size_t),
                ("PeakJobMemoryUsed", ctypes.c_size_t),
            ]

        kernel32.CreateJobObjectW.argtypes = [ctypes.c_void_p, wintypes.LPCWSTR]
        kernel32.CreateJobObjectW.restype = wintypes.HANDLE
        kernel32.SetInformationJobObject.argtypes = [wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD]
        kernel32.SetInformationJobObject.restype = wintypes.BOOL
        kernel32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
        kernel32.OpenProcess.restype = wintypes.HANDLE
        kernel32.AssignProcessToJobObject.argtypes = [wintypes.HANDLE, wintypes.HANDLE]
        kernel32.AssignProcessToJobObject.restype = wintypes.BOOL
        kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
        kernel32.CloseHandle.restype = wintypes.BOOL

        job = kernel32.CreateJobObjectW(None, None)
        if not job:
            return None

        info = _JOBOBJECT_EXTENDED_LIMIT_INFORMATION()
        # JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE (0x2000) | JOB_OBJECT_LIMIT_JOB_MEMORY (0x0200)
        info.BasicLimitInformation.LimitFlags = 0x2000 | 0x0200
        info.JobMemoryLimit = max(128, int(memory_limit_mb)) * 1024 * 1024
        ok_info = kernel32.SetInformationJobObject(job, 9, ctypes.byref(info), ctypes.sizeof(info))
        if not ok_info:
            kernel32.CloseHandle(job)
            return None

        # PROCESS_SET_QUOTA (0x0100) | PROCESS_TERMINATE (0x0001)
        proc_handle = kernel32.OpenProcess(0x0100 | 0x0001, False, pid)
        if not proc_handle:
            kernel32.CloseHandle(job)
            return None
        try:
            assigned = kernel32.AssignProcessToJobObject(job, proc_handle)
            if not assigned:
                kernel32.CloseHandle(job)
                return None
        finally:
            kernel32.CloseHandle(proc_handle)
        return int(job)
    except Exception as exc:
        logger.debug("Win32 Job Object attachment skipped: %s", exc)
        return None


def _close_windows_job(job_handle: Optional[int]) -> None:
    if os.name != "nt" or not job_handle:
        return
    try:
        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel32.CloseHandle(ctypes.c_void_p(job_handle))
    except Exception:
        pass


class SubprocessRunner:
    """Per-task isolated subprocess supervisor with secret stripping, concurrency cap, memory/timeout kill, and cleanup."""

    def __init__(self, tmp_root: Path, max_concurrency: int = 2) -> None:
        self.tmp_root = tmp_root
        self.tmp_root.mkdir(parents=True, exist_ok=True)
        self._sem = asyncio.Semaphore(max(1, max_concurrency))
        self._active_cancels: dict[str, asyncio.Event] = {}

    @staticmethod
    def build_sanitized_env() -> dict[str, str]:
        """Allowlist-only environment for child quant jobs; strips all secrets and tokens."""
        clean: dict[str, str] = {}
        for k, v in os.environ.items():
            upper = k.upper()
            if upper in _ENV_ALLOWLIST:
                clean[k] = v
        clean["PYTHONIOENCODING"] = "utf-8"
        clean["PYTHONUTF8"] = "1"
        clean["PYTHONPATH"] = str(_BACKEND_ROOT)
        clean["POLARS_MAX_THREADS"] = "2"
        return clean

    def cancel(self, job_id: str) -> bool:
        ev = self._active_cancels.get(job_id)
        if ev is not None:
            ev.set()
            return True
        return False

    def cancel_all(self) -> None:
        for ev in list(self._active_cancels.values()):
            ev.set()

    async def run_job(
        self,
        job_id: str,
        mode: JobMode,
        payload: dict[str, Any],
        *,
        slice_dir: Optional[Path] = None,
        timeout_seconds: float = 60.0,
        memory_limit_mb: int = 1024,
        on_progress: Optional[ProgressCallback] = None,
        cancel_event: Optional[asyncio.Event] = None,
    ) -> SubprocessResult:
        t0 = time.perf_counter()
        internal_cancel = cancel_event or asyncio.Event()
        self._active_cancels[job_id] = internal_cancel

        work_dir = slice_dir if slice_dir is not None else (self.tmp_root / f"job_{job_id}_{uuid.uuid4().hex[:6]}")
        work_dir.mkdir(parents=True, exist_ok=True)
        job_file = work_dir / "_job.json"
        result_file = work_dir / "_result.json"

        job_spec = {
            "job_id": job_id,
            "mode": mode,
            "slice_dir": str(work_dir.resolve()),
            "result_file": str(result_file.resolve()),
            "payload": payload,
        }
        job_file.write_text(json.dumps(job_spec, ensure_ascii=False), encoding="utf-8")

        job_handle: Optional[int] = None
        proc: Optional[subprocess.Popen[bytes]] = None
        timed_out = False
        cancelled = False

        try:
            async with self._sem:
                if internal_cancel.is_set():
                    return SubprocessResult(
                        ok=False,
                        error="任务已取消",
                        cancelled=True,
                        duration_ms=int((time.perf_counter() - t0) * 1000),
                    )

                popen_kwargs: dict[str, Any] = {
                    "stdout": subprocess.PIPE,
                    "stderr": subprocess.PIPE,
                    "env": self.build_sanitized_env(),
                    "cwd": str(_BACKEND_ROOT),
                }
                if os.name != "nt":
                    mem_bytes = max(128, int(memory_limit_mb)) * 1024 * 1024

                    def _posix_limits() -> None:
                        import resource

                        os.setsid()
                        try:
                            resource.setrlimit(resource.RLIMIT_AS, (mem_bytes, mem_bytes))
                        except (ValueError, OSError):
                            pass

                    popen_kwargs["preexec_fn"] = _posix_limits

                # Use subprocess.Popen via threads so isolated jobs work on Windows SelectorEventLoop (uvicorn --reload).
                proc = subprocess.Popen(
                    [
                        sys.executable,
                        "-m",
                        "app.quant.worker_entry",
                        str(job_file.resolve()),
                    ],
                    **popen_kwargs,
                )
                if os.name == "nt":
                    job_handle = _attach_windows_job(proc.pid, memory_limit_mb)

                loop = asyncio.get_running_loop()
                progress_queue: asyncio.Queue[Optional[dict[str, Any]]] = asyncio.Queue()

                def _read_stdout_sync() -> None:
                    assert proc is not None and proc.stdout is not None
                    try:
                        for raw in proc.stdout:
                            line = raw.decode("utf-8", errors="replace").strip()
                            if not line:
                                continue
                            try:
                                msg = json.loads(line)
                            except json.JSONDecodeError:
                                continue
                            if msg.get("type") == "progress" and on_progress is not None:
                                loop.call_soon_threadsafe(progress_queue.put_nowait, msg)
                    finally:
                        try:
                            proc.stdout.close()
                        except Exception:
                            pass
                        loop.call_soon_threadsafe(progress_queue.put_nowait, None)

                def _read_stderr_sync() -> str:
                    assert proc is not None and proc.stderr is not None
                    try:
                        raw = proc.stderr.read()
                        return raw.decode("utf-8", errors="replace").strip()
                    finally:
                        try:
                            proc.stderr.close()
                        except Exception:
                            pass

                async def _consume_progress() -> None:
                    while True:
                        msg = await progress_queue.get()
                        if msg is None:
                            break
                        if on_progress is not None:
                            try:
                                await on_progress(msg)
                            except Exception:
                                pass

                stdout_task = asyncio.create_task(asyncio.to_thread(_read_stdout_sync))
                stderr_task = asyncio.create_task(asyncio.to_thread(_read_stderr_sync))
                progress_task = asyncio.create_task(_consume_progress())
                wait_task = asyncio.create_task(asyncio.to_thread(proc.wait))
                cancel_task = asyncio.create_task(internal_cancel.wait())

                done, pending = await asyncio.wait(
                    {wait_task, cancel_task},
                    timeout=timeout_seconds,
                    return_when=asyncio.FIRST_COMPLETED,
                )

                if not done:
                    timed_out = True
                    await self._terminate_proc(proc, job_handle)
                elif cancel_task in done and wait_task not in done:
                    cancelled = True
                    await self._terminate_proc(proc, job_handle)

                for p in pending:
                    p.cancel()
                await asyncio.gather(wait_task, stdout_task, stderr_task, progress_task, return_exceptions=True)

                stderr_text = stderr_task.result() if stderr_task.done() and not stderr_task.cancelled() and not stderr_task.exception() else ""
                exit_code = proc.returncode if proc.returncode is not None else -1
                duration_ms = int((time.perf_counter() - t0) * 1000)

                if timed_out:
                    return SubprocessResult(
                        ok=False,
                        error=f"任务执行超时（>{timeout_seconds:.1f}s），已安全终止子进程",
                        exit_code=exit_code,
                        timed_out=True,
                        duration_ms=duration_ms,
                    )
                if cancelled:
                    return SubprocessResult(
                        ok=False,
                        error="任务已由用户中止",
                        exit_code=exit_code,
                        cancelled=True,
                        duration_ms=duration_ms,
                    )

                if result_file.exists():
                    parsed = json.loads(result_file.read_text(encoding="utf-8"))
                    if parsed.get("ok"):
                        return SubprocessResult(
                            ok=True,
                            data=parsed.get("data") or {},
                            exit_code=exit_code,
                            duration_ms=duration_ms,
                        )
                    return SubprocessResult(
                        ok=False,
                        error=str(parsed.get("error") or "子进程任务执行失败"),
                        exit_code=exit_code,
                        duration_ms=duration_ms,
                    )

                err_msg = stderr_text[-500:] if stderr_text else f"子进程异常退出（code={exit_code}）"
                return SubprocessResult(
                    ok=False,
                    error=err_msg,
                    exit_code=exit_code,
                    duration_ms=duration_ms,
                )
        finally:
            self._active_cancels.pop(job_id, None)
            _close_windows_job(job_handle)
            shutil.rmtree(work_dir, ignore_errors=True)

    @staticmethod
    async def _terminate_proc(proc: subprocess.Popen[bytes], job_handle: Optional[int]) -> None:
        if proc.poll() is not None:
            return
        try:
            if os.name == "nt":
                if job_handle:
                    try:
                        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
                        kernel32.TerminateJobObject(ctypes.c_void_p(job_handle), 1)
                    except Exception:
                        pass
                proc.kill()
            else:
                try:
                    os.killpg(os.getpgid(proc.pid), signal.SIGKILL)
                except OSError:
                    proc.kill()
        except ProcessLookupError:
            pass
        try:
            await asyncio.to_thread(proc.wait, 3.0)
        except subprocess.TimeoutExpired:
            pass

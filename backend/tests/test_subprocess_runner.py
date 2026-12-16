import asyncio
from pathlib import Path

import pytest

from app.quant.subprocess_runner import SubprocessRunner


@pytest.mark.asyncio
async def test_subprocess_runner_strips_secrets_enforces_timeout_cancel_and_cleanup(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("APP_SECRET_KEY", "super-secret-value")
    monkeypatch.setenv("APP_ACCESS_TOKEN", "top-secret-token")
    monkeypatch.setenv("OPENAI_API_KEY", "sk-leak-check")

    runner = SubprocessRunner(tmp_path / "tmp_slices", max_concurrency=2)
    slice_dir = tmp_path / "tmp_slices" / "job_env"
    slice_dir.mkdir(parents=True)
    (slice_dir / "dummy.parquet").write_bytes(b"123")

    res = await runner.run_job(
        "job_env",
        "echo_test",
        {"action": "inspect_env"},
        slice_dir=slice_dir,
        timeout_seconds=10,
    )
    assert res.ok is True
    env_keys = set(res.data["env_keys"])
    assert "APP_SECRET_KEY" not in env_keys
    assert "APP_ACCESS_TOKEN" not in env_keys
    assert "OPENAI_API_KEY" not in env_keys
    assert not slice_dir.exists()

    # Timeout kill test
    slice_t = tmp_path / "tmp_slices" / "job_timeout"
    slice_t.mkdir(parents=True)
    res_timeout = await runner.run_job(
        "job_timeout",
        "echo_test",
        {"action": "sleep", "seconds": 15},
        slice_dir=slice_t,
        timeout_seconds=0.8,
    )
    assert res_timeout.ok is False and res_timeout.timed_out is True
    assert not slice_t.exists()

    # Cancel test
    slice_c = tmp_path / "tmp_slices" / "job_cancel"
    slice_c.mkdir(parents=True)
    cancel_ev = asyncio.Event()

    async def _trigger() -> None:
        await asyncio.sleep(0.3)
        cancel_ev.set()

    asyncio.create_task(_trigger())
    res_cancel = await runner.run_job(
        "job_cancel",
        "echo_test",
        {"action": "sleep", "seconds": 15},
        slice_dir=slice_c,
        timeout_seconds=10,
        cancel_event=cancel_ev,
    )
    assert res_cancel.ok is False and res_cancel.cancelled is True
    assert not slice_c.exists()


def test_subprocess_runner_works_on_selector_event_loop(tmp_path: Path) -> None:
    """Regression test: uvicorn --reload on Windows uses SelectorEventLoop, where asyncio.create_subprocess_exec raises NotImplementedError."""
    loop = asyncio.SelectorEventLoop()
    try:
        async def _run() -> None:
            runner = SubprocessRunner(tmp_path / "tmp_sel", max_concurrency=1)
            res = await runner.run_job(
                "job_selector",
                "echo_test",
                {"action": "inspect_env"},
                timeout_seconds=10,
            )
            assert res.ok is True
            assert "env_keys" in res.data

        loop.run_until_complete(_run())
    finally:
        loop.close()

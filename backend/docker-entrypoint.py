"""Container entrypoint that prepares host-mounted data directory permissions before dropping to appuser."""

from __future__ import annotations

import os
import sys
from pathlib import Path


def _prepare_and_drop_privileges() -> None:
    data_dir = Path(os.environ.get("APP_DATA_DIR", "/app/data"))
    for sub in (data_dir, data_dir / "cache", data_dir / "tmp_slices"):
        sub.mkdir(parents=True, exist_ok=True)

    if hasattr(os, "geteuid") and os.geteuid() == 0:
        import pwd

        pw = pwd.getpwnam("appuser")
        uid, gid = pw.pw_uid, pw.pw_gid
        for path in (data_dir, *data_dir.rglob("*")):
            try:
                os.chown(path, uid, gid)
            except OSError:
                pass
        if hasattr(os, "initgroups"):
            os.initgroups(pw.pw_name, gid)
        os.setgid(gid)
        os.setuid(uid)
        os.environ["HOME"] = pw.pw_dir


def main() -> None:
    if len(sys.argv) < 2:
        raise SystemExit("Usage: docker-entrypoint.py <command> [args...]")
    _prepare_and_drop_privileges()
    os.execvp(sys.argv[1], sys.argv[1:])


if __name__ == "__main__":
    main()

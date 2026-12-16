"""Start or inspect the local backend's resumable A-share history jobs."""

import argparse
import json
import os
import time
from urllib.error import URLError
from urllib.request import ProxyHandler, Request, build_opener

API = "http://127.0.0.1:8000/api/sync"
client = build_opener(ProxyHandler({}))


def request(action, body=None):
    headers = {"Content-Type": "application/json"}
    if token := os.getenv("APP_ACCESS_TOKEN"):
        headers["X-Access-Token"] = token
    data = None if body is None else json.dumps(body).encode()
    req = Request(f"{API}/{action}", data=data, headers=headers)
    with client.open(req, timeout=30) as response:
        return json.load(response)


def report(state):
    last = state["last_sync"]
    fields = (
        "task",
        "status",
        "done",
        "total",
        "workers",
        "remaining",
        "bars",
        "stopped_after_failures",
    )
    print(
        json.dumps(
            {
                "running": state["running"],
                "database_rows": state["coverage"]["daily_bars"]["rows"],
                **{key: last[key] for key in fields if key in last},
            }
        ),
        flush=True,
    )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--extra",
        action="store_true",
        help="reports, valuations and sector histories in parallel with daily bars",
    )
    parser.add_argument("--workers", type=int, choices=range(1, 9), default=6)
    parser.add_argument("--years", type=int, choices=range(1, 21), default=3)
    parser.add_argument(
        "--limit", type=int, default=0, help="0 processes all pending symbols"
    )
    actions = parser.add_mutually_exclusive_group()
    actions.add_argument("--status", action="store_true")
    actions.add_argument("--cancel", action="store_true")
    actions.add_argument(
        "--wait", action="store_true", help="start or follow until the job stops"
    )
    args = parser.parse_args()
    if args.limit < 0:
        parser.error("--limit must be nonnegative")
    if args.extra:
        state = request("extra")
        if args.status:
            print(json.dumps(state))
            return
        if args.cancel:
            if not state["running"]:
                parser.error("No active extra history job")
            print(request("extra/cancel", {}))
            return
        if state["running"] and not args.wait:
            parser.error("Extra history job already running")
        if not state["running"]:
            response = request(
                "extra",
                {
                    "workers": args.workers,
                    "years": args.years,
                    "limit_codes": args.limit,
                },
            )
            if not response["accepted"]:
                parser.error("Backend declined the extra history job")
            print("Extra history started. Use --extra --status for progress.")
        while args.wait:
            time.sleep(5)
            state = request("extra")
            print(json.dumps(state), flush=True)
            if not state["running"]:
                return 0 if state.get("status") == "completed" else 2
        return
    state = request("status")
    active = state["running"] and state["last_sync"].get("task") == "backfill"
    if args.status:
        report(state)
        return
    if args.cancel:
        if not active:
            parser.error("No active daily backfill")
        print(request("cancel", {}))
        return
    if state["running"]:
        if not (active and args.wait):
            report(state)
            parser.error("A sync job is already running")
    else:
        result = request(
            "trigger",
            {
                "mode": "backfill",
                "workers": args.workers,
                "years": args.years,
                "limit_codes": args.limit,
            },
        )
        if not result["accepted"]:
            parser.error("Backend declined this job")
        print("Daily backfill started. Use --status for progress.", flush=True)
    if args.wait:
        while True:
            time.sleep(5)
            state = request("status")
            report(state)
            if not state["running"]:
                return 0 if state["last_sync"].get("status") == "completed" else 2


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except (URLError, TimeoutError) as exc:
        raise SystemExit(
            f"Cannot access {API}: {exc}. Check backend and use --status."
        ) from exc

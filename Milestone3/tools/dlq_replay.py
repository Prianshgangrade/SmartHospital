"""DLQ inspection & replay CLI (D19, 03): lists, replays, or purges dead-lettered messages.

Usage:
  python -m tools.dlq_replay list <subscription>
  python -m tools.dlq_replay replay <subscription> [--limit N]
  python -m tools.dlq_replay purge <subscription>
"""
from __future__ import annotations

import argparse
import json
import sqlite3
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from common import config  # noqa: E402
from common.events.bus import LocalBus  # noqa: E402


def list_dlq(bus: LocalBus, sub: str) -> list[dict]:
    return bus.dead_letters(sub)


def replay_dlq(bus: LocalBus, sub: str, limit: int | None = None) -> int:
    c = sqlite3.connect(bus.path, timeout=30)
    try:
        rows = c.execute(
            "SELECT id, body FROM deliveries WHERE subscription=? AND status='dead' ORDER BY id",
            (sub,),
        ).fetchall()
        if limit is not None:
            rows = rows[:limit]
        n = 0
        for row_id, body in rows:
            try:
                json.loads(body)
            except ValueError:
                continue
            c.execute(
                "UPDATE deliveries SET status='pending', delivery_count=0, locked_until=0, "
                "dead_reason=NULL, dead_desc=NULL WHERE id=?",
                (row_id,),
            )
            n += 1
        c.commit()
        return n
    finally:
        c.close()


def purge_dlq(bus: LocalBus, sub: str) -> int:
    c = sqlite3.connect(bus.path, timeout=30)
    try:
        cur = c.execute("DELETE FROM deliveries WHERE subscription=? AND status='dead'", (sub,))
        c.commit()
        return int(cur.rowcount or 0)
    finally:
        c.close()


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("action", choices=["list", "replay", "purge"])
    ap.add_argument("subscription")
    ap.add_argument("--bus-path", default=str(config.work_dir("bus.db")))
    ap.add_argument("--limit", type=int, default=None)
    args = ap.parse_args(argv)
    bus = LocalBus(args.bus_path, seed_topology=False)
    if args.action == "list":
        items = list_dlq(bus, args.subscription)
        print(json.dumps(items, indent=2))
        return 0
    if args.action == "replay":
        n = replay_dlq(bus, args.subscription, limit=args.limit)
        print(f"requeued {n} message(s) for {args.subscription}")
        return 0
    n = purge_dlq(bus, args.subscription)
    print(f"purged {n} dead-letter message(s) for {args.subscription}")
    return 0


if __name__ == "__main__":
    sys.exit(main())

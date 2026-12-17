"""Provision Azure Service Bus topics, subscriptions, and SQL filters from events/topology.json.

Usage:
    python scripts/setup_servicebus.py [--dry-run]
"""
from __future__ import annotations

import argparse
import json
import sys
from datetime import timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from common import config  # noqa: E402

TOPOLOGY_FILE = ROOT / "events" / "topology.json"


def build_plan() -> dict:
    topo = json.loads(TOPOLOGY_FILE.read_text(encoding="utf-8"))
    topics = sorted(topo["topics"].keys())
    subs = []
    for sub in topo["subscriptions"]:
        evs = sub.get("event_types") or []
        sql = "1=1" if not evs else "event_type IN (" + ", ".join(f"'{e}'" for e in evs) + ")"
        subs.append({"topic": sub["topic"], "subscription": sub["subscription"], "sql_filter": sql})
    return {"topics": topics, "subscriptions": subs}


def apply_topology(admin: object | None = None, *, dry_run: bool = False) -> dict:
    plan = build_plan()
    if dry_run:
        return {"dry_run": True, "topics": len(plan["topics"]), "subscriptions": len(plan["subscriptions"])}

    from azure.servicebus.management import ServiceBusAdministrationClient, SqlRuleFilter

    if admin is None:
        cs = config.get("SERVICEBUS_CONNECTION_STRING")
        ns = config.get("SERVICEBUS_NAMESPACE")
        if cs:
            admin = ServiceBusAdministrationClient.from_connection_string(cs)
        elif ns:
            from azure.identity import DefaultAzureCredential
            admin = ServiceBusAdministrationClient(ns, DefaultAzureCredential())
        else:
            raise ValueError("SERVICEBUS_CONNECTION_STRING or SERVICEBUS_NAMESPACE must be set")

    max_delivery = config.get_int("EVENT_MAX_DELIVERY", 5)
    created_topics = 0
    created_subs = 0

    existing_topics = {t.name for t in admin.list_topics()}
    for topic in plan["topics"]:
        if topic not in existing_topics:
            admin.create_topic(
                topic,
                requires_duplicate_detection=True,
                duplicate_detection_history_time_window=timedelta(minutes=10),
                default_message_time_to_live=timedelta(days=14),
                max_size_in_megabytes=1024,
                enable_partitioning=False,
            )
            created_topics += 1

    for sub in plan["subscriptions"]:
        tname, sname, sql = sub["topic"], sub["subscription"], sub["sql_filter"]
        existing_subs = {s.name for s in admin.list_subscriptions(tname)}
        if sname not in existing_subs:
            admin.create_subscription(
                tname,
                sname,
                max_delivery_count=max_delivery,
                lock_duration=timedelta(minutes=1),
                default_message_time_to_live=timedelta(days=14),
                dead_lettering_on_message_expiration=True,
                dead_lettering_on_filter_evaluation_exceptions=True,
                requires_session=False,
            )
            created_subs += 1
        rules = {r.name for r in admin.list_rules(tname, sname)}
        if "$Default" in rules:
            admin.delete_rule(tname, sname, "$Default")
        if "by-type" not in rules:
            admin.create_rule(tname, sname, "by-type", filter=SqlRuleFilter(sql))

    return {
        "dry_run": False,
        "topics_total": len(plan["topics"]),
        "subscriptions_total": len(plan["subscriptions"]),
        "created_topics": created_topics,
        "created_subscriptions": created_subs,
    }


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Create Service Bus topics and subscriptions from topology.")
    ap.add_argument("--dry-run", action="store_true", help="Print planned entity counts without connecting.")
    args = ap.parse_args(argv)
    res = apply_topology(dry_run=args.dry_run)
    print(json.dumps(res, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

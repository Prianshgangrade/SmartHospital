"""Orchestrator scheduler loop (D17, D21, D22, 06 7.4/7.6): approval expiry, daily brief, retention purge."""
from __future__ import annotations

import threading
from datetime import UTC, datetime, timedelta, timezone
from zoneinfo import ZoneInfo

from sqlalchemy import delete, select

from agents.orchestrator import approvals
from agents.orchestrator.models import ApprovalTask, Conversation, OpsBrief, Run
from agents.orchestrator.rest import service_token
from common import config, metrics
from common import logging as shlog
from common.db import session_scope, utcnow
from common.errors import AppError

log = shlog.get_logger("orchestrator.scheduler")


def expire_due_tasks(svc, now: datetime | None = None) -> int:
    """Expire pending approval tasks past due_at, escalate to administrator, and close paused thread."""
    now = now or utcnow()
    due_ids = approvals.due_tasks(svc.sf, now)
    expired = 0
    for tid in due_ids:
        with session_scope(svc.sf) as s:
            t = s.get(ApprovalTask, tid)
            if t is None or t.status != "pending" or t.due_at > now:
                continue
            approvals.mark_expired(s, t, now)
            conv_id, kind = t.conversation_id, t.action_kind
            expired += 1
        try:
            tok = service_token(["notify:send"]) or ""
            svc.rest.notify(
                tok,
                {
                    "recipient": {"type": "role", "ref": "administrator"},
                    "template_code": "approval_expired",
                    "params": {"task_id": tid, "action_kind": kind},
                    "urgency": "urgent",
                },
                f"approval-expired-{tid}",
            )
        except AppError as exc:
            log.warning("approval.escalation_notify_failed", error_code=exc.code, ref=tid)
        try:
            cfg = {"configurable": {"thread_id": conv_id}}
            svc.chat_graph.update_state(
                cfg,
                {"status": "FAILED", "error": {"code": "APPROVAL_EXPIRED", "message": "approval expired"}},
                as_node="audit",
            )
        except Exception:  # noqa: BLE001
            pass
    if expired:
        metrics.add("sh.failed_work.open", expired, service="orchestrator", kind="approval")
    return expired


def purge_old_runs(svc, now: datetime | None = None) -> int:
    now = now or utcnow()
    days = config.get_int("CHECKPOINT_RETENTION_DAYS", 7)
    cutoff = now - timedelta(days=days)
    with session_scope(svc.sf) as s:
        r1 = s.execute(delete(Run).where(Run.created_at < cutoff)).rowcount or 0
        r2 = s.execute(delete(Conversation).where(Conversation.updated_at < cutoff)).rowcount or 0
        return int(r1) + int(r2)


def maybe_run_daily_brief(svc, now_utc: datetime | None = None) -> bool:
    now_utc = now_utc or datetime.now(UTC)
    try:
        tz = ZoneInfo(str(config.get("HOSPITAL_TZ", "Asia/Kolkata")))
    except Exception:  # noqa: BLE001
        tz = timezone(timedelta(hours=5, minutes=30))
    local = now_utc.astimezone(tz)
    hhmm = str(config.get("OPS_BRIEF_TIME", "07:30"))
    try:
        hh, mm = [int(x) for x in hhmm.split(":", 1)]
    except ValueError:
        hh, mm = 7, 30
    if (local.hour, local.minute) < (hh, mm):
        return False
    day_start_utc = local.replace(hour=0, minute=0, second=0, microsecond=0).astimezone(UTC).replace(tzinfo=None)
    with session_scope(svc.sf) as s:
        exists = s.scalar(
            select(OpsBrief.brief_id).where(OpsBrief.trigger == "scheduled", OpsBrief.generated_at >= day_start_utc)
        )
    if exists:
        return False
    try:
        svc.generate_brief(window_hours=24, trigger="scheduled", caller={"sub": "svc:orchestrator", "role": "service"})
        return True
    except Exception:  # noqa: BLE001
        return False


class OrchestratorScheduler:
    def __init__(self, svc, interval_sec: float | None = None):
        self.svc = svc
        self.interval = interval_sec or config.get_float("SCHEDULER_INTERVAL_SEC", 30.0)
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None

    def tick(self) -> None:
        expire_due_tasks(self.svc)
        purge_old_runs(self.svc)
        maybe_run_daily_brief(self.svc)

    def _loop(self) -> None:
        while not self._stop.is_set():
            try:
                self.tick()
            except Exception as exc:  # noqa: BLE001
                log.error("scheduler.tick_failed", exc=exc)
            self._stop.wait(self.interval)

    def start(self) -> None:
        if self._thread and self._thread.is_alive():
            return
        self._stop.clear()
        self._thread = threading.Thread(target=self._loop, daemon=True, name="orchestrator-scheduler")
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        if self._thread:
            self._thread.join(timeout=3)

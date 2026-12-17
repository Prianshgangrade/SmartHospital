"""Seed data owned by notification: the 17 templates of 02 section 10. Idempotent.
Run: python -m services.notification.app.seed. Fixture keys: template codes (e.g. `reminder_24h`, `reminder_2h`)."""
from __future__ import annotations

from common.db import create_all, make_engine, make_session_factory, session_scope
from services.notification.app.models import Template

TEMPLATES: dict[str, tuple[str, str | None, str]] = {
    "registration_welcome": ("any", "Welcome to CityCare", "Welcome to CityCare {{name}}. Your registration is complete."),
    "appointment_confirmation": ("any", "Appointment confirmed",
                                 "Your appointment {{appointment_id}} is confirmed for {{date}} at {{time}}."),
    "appointment_rescheduled": ("any", "Appointment rescheduled",
                                "Your appointment {{appointment_id}} is moved to {{date}} at {{time}}."),
    "appointment_cancelled": ("any", "Appointment cancelled",
                              "Your appointment {{appointment_id}} on {{date}} at {{time}} is cancelled."),
    "reminder_24h": ("any", "Appointment reminder",
                     "Reminder: appointment {{appointment_id}} is tomorrow, {{date}} at {{time}}."),
    "reminder_2h": ("any", "Appointment reminder",
                    "Reminder: appointment {{appointment_id}} is in about 2 hours, {{date}} at {{time}}."),
    "critical_lab_alert": ("any", "Critical lab value",
                           "CRITICAL lab alert {{alert_id}}: order {{order_id}}, test {{test_code}}. Please review now."),
    "critical_lab_overdue": ("any", "Critical lab value not acknowledged",
                             "OVERDUE critical alert {{alert_id}}: order {{order_id}}, test {{test_code}}."),
    "lab_result_ready": ("any", "Lab result ready", "Result {{result_ref}} for order {{order_id}} is ready."),
    "stock_below_reorder": ("email", "Stock below reorder level",
                            "Drug {{drug_id}} is at {{current_stock}} (reorder level {{reorder_level}})."),
    "admission_notice": ("any", "Admission notice", "Admission {{admission_id}} has been recorded."),
    "discharge_notice": ("any", "Discharge notice", "Discharge for admission {{admission_id}} has been recorded."),
    "invoice_ready": ("any", "Your invoice is ready", "Invoice {{invoice_id}} is ready. Please check the portal."),
    "payment_receipt": ("any", "Payment receipt", "Payment {{payment_id}} for invoice {{invoice_id}} was received."),
    "bill_explanation": ("any", "Your bill explained", "{{explanation}}"),
    "discharge_instructions": ("any", "Discharge instructions", "{{instructions}}"),
    "approval_expired": ("email", "Approval task expired", "Approval task {{task_id}} expired without a decision."),
}


def seed_templates(session_factory) -> int:
    n = 0
    with session_scope(session_factory) as s:
        for code, (ch, subj, body) in TEMPLATES.items():
            if s.get(Template, code) is None:
                s.add(Template(template_code=code, channel=ch, subject=subj, body=body))
                n += 1
    return n


def seed(session_factory=None) -> dict:
    if session_factory is None:
        eng = make_engine("notification-service")
        create_all(eng)
        session_factory = make_session_factory(eng)
    return {"created": seed_templates(session_factory), "fixtures": sorted(TEMPLATES)}


if __name__ == "__main__":
    print(seed())

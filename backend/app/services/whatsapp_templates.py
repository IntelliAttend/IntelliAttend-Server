"""WhatsApp template catalog — the messages IntelliAttend sends by design.

Categories follow Meta's WhatsApp Business Platform rules:

  authentication  one-time codes; fixed format, no promotional content
  utility         transactional updates parents opted into (absence, exams,
                  holidays, fees). Anything selling something new is
                  marketing and does not belong here.

Every template starts as ``draft`` (pending Meta approval). Until a college
is onboarded on the official Meta Cloud API, messages are delivered as
rendered text through the self-hosted OpenWA gateway; the catalog is the
single place to submit from when that onboarding happens. See
docs/whatsapp/WHATSAPP_DESIGN.md.
"""

from __future__ import annotations

import copy

TEMPLATES: list[dict] = [
    {
        "key": "guardian_otp",
        "name": "Guardian phone verification",
        "category": "authentication",
        "variables": ["code"],
        "body": "{{1}} is your verification code. It expires in 5 minutes. Do not share it with anyone.",
        "status": "draft",
    },
    {
        "key": "absence_alert",
        "name": "Student absence alert",
        "category": "utility",
        "variables": ["student_name", "date", "class_name"],
        "body": "{{1}} was marked absent on {{2}} ({{3}}). Reply to this message if you have any questions.",
        "status": "draft",
    },
    {
        "key": "late_arrival",
        "name": "Late arrival alert",
        "category": "utility",
        "variables": ["student_name", "date", "arrival_time"],
        "body": "{{1}} arrived late on {{2}} at {{3}}.",
        "status": "draft",
    },
    {
        "key": "holiday_notice",
        "name": "Holiday / event notice",
        "category": "utility",
        "variables": ["title", "date", "detail"],
        "body": "{{1}} on {{2}}. {{3}}",
        "status": "draft",
    },
    {
        "key": "exam_alert",
        "name": "Exam alert",
        "category": "utility",
        "variables": ["exam_name", "date", "time_and_venue"],
        "body": "{{1}} is scheduled on {{2}}, {{3}}. Please ensure your child reaches the venue on time.",
        "status": "draft",
    },
    {
        "key": "fee_due_reminder",
        "name": "Fee due reminder",
        "category": "utility",
        "variables": ["student_name", "amount", "due_date"],
        "body": "Fee payment of {{2}} for {{1}} is due on {{3}}. Please contact the school office if you have already paid.",
        "status": "draft",
    },
]

_BY_KEY = {t["key"]: t for t in TEMPLATES}


def list_templates() -> list[dict]:
    """The full catalog (copies — callers must not mutate the source)."""
    return copy.deepcopy(TEMPLATES)


def get_template(key: str) -> dict:
    try:
        return _BY_KEY[key]
    except KeyError:
        raise ValueError(f"Unknown WhatsApp template: {key}") from None


def render_template(key: str, values: list[str]) -> str:
    """Substitute {{1}}, {{2}}, ... with values, in order.

    Raises ValueError for an unknown key or a wrong number of values, so a
    malformed send fails before anything reaches a parent's phone.
    """
    template = get_template(key)
    expected = len(template["variables"])
    if len(values) != expected:
        raise ValueError(
            f"Template '{key}' expects {expected} value(s) for "
            f"{template['variables']}, got {len(values)}."
        )
    text = template["body"]
    for i, value in enumerate(values, start=1):
        text = text.replace(f"{{{{{i}}}}}", str(value))
    return text

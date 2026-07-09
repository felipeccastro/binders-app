"""Per-binder automations: when X (optionally if condition) then do Y.

Triggers (`Automation.trigger_type`):
  card_created      — a card was just added to the binder
  status_changed    — config: {"to_status_id": int} (optional; matches any if omitted)
  field_changed     — config: {"field_id": int} (the custom field that changed)
  due_date_reached  — config: {"days_before": int} (0 = on the due date, positive =
                      N days before, negative = N days after). Fired once per day by
                      the nightly scheduler (services.scheduler), not by a route.

Condition: a formula expression (reuses services.formulas). Empty → always run.
The expression sees this card's custom field values via {field_key} and a few
built-in card attrs: {title}, {due_date}, {status}, {assignee_id}.

Actions (`Automation.actions_json`): list of {"type": <name>, "config": {...}}
  set_status        config: {"status_id": int}
  set_field         config: {"field_id": int, "value": <str|number|bool>}
  set_due_offset    config: {"days": int}  — due_date = today + N
  notify_assignee   config: {"message": str}  — render with .format(card=...)
  send_email        config: {"to": str|"assignee", "subject": str, "body": str}

Send_email uses SMTP if SMTP_HOST is set in the env; otherwise it falls back to
recording an Activity row so the user can see what *would* have been sent.

Recursion: each (card, trigger) pair is tracked in a thread-local set so a
chain of actions can't loop forever. If automation A's action triggers
automation B, that's fine — but A→A or a cycle is broken.
"""

from __future__ import annotations

import datetime
import json
import os
import smtplib
import threading
from email.message import EmailMessage
from typing import Any

from peewee import DoesNotExist

from models import (
    Activity, Automation, Card, FieldDef, FieldValue, Notification, Status, User,
)
from services.formulas import FormulaError, evaluate as eval_formula


VALID_TRIGGERS = ("card_created", "status_changed", "field_changed", "due_date_reached")

VALID_ACTION_TYPES = (
    "set_status",
    "set_field",
    "set_due_offset",
    "notify_assignee",
    "send_email",
)


# ---------------------------------------------------------------------------
# Recursion guard
# ---------------------------------------------------------------------------


_local = threading.local()


def _stack() -> set:
    s = getattr(_local, "stack", None)
    if s is None:
        s = set()
        _local.stack = s
    return s


# ---------------------------------------------------------------------------
# Public trigger entry points (called from routes)
# ---------------------------------------------------------------------------


def fire_card_created(card: Card, user: User | None) -> None:
    _fire(card, user, "card_created", extra={})


def fire_status_changed(
    card: Card, user: User | None,
    old_status_id: int | None, new_status_id: int | None,
) -> None:
    _fire(card, user, "status_changed",
          extra={"old_status_id": old_status_id, "new_status_id": new_status_id})


def fire_field_changed(card: Card, user: User | None, field: FieldDef) -> None:
    _fire(card, user, "field_changed", extra={"field_id": field.id})


def fire_due_date_reached(
    card: Card, user: User | None, days_until_due: int
) -> None:
    """Fired by the nightly scheduler for each card that has a due date.

    `days_until_due` is (due_date - today) in whole days; an automation with
    `days_before == days_until_due` matches (so 0 fires on the due date, 2
    fires two days before, -1 the day after).
    """
    _fire(card, user, "due_date_reached", extra={"days_until_due": days_until_due})


# ---------------------------------------------------------------------------
# Core
# ---------------------------------------------------------------------------


def _fire(
    card: Card, user: User | None, trigger: str, *, extra: dict
) -> None:
    key = (card.id, trigger)
    stack = _stack()
    if key in stack:
        return
    stack.add(key)
    try:
        automations = list(
            Automation.select()
            .where(
                (Automation.binder == card.binder_id)
                & (Automation.active == True)  # noqa: E712
                & (Automation.trigger_type == trigger)
            )
            .order_by(Automation.position, Automation.id)
        )
        for a in automations:
            if not _trigger_matches(a, extra):
                continue
            if not _condition_passes(a, card):
                continue
            try:
                _run_actions(a, card, user)
            except Exception as e:  # noqa: BLE001
                # Don't let one broken automation block the rest.
                Activity.create(
                    card=card,
                    actor=user,
                    kind="automation_error",
                    payload_json=json.dumps({
                        "automation_id": a.id,
                        "automation_name": a.name,
                        "error": str(e),
                    }),
                )
                continue
            Automation.update(
                last_fired_at=datetime.datetime.now(),
                run_count=Automation.run_count + 1,
            ).where(Automation.id == a.id).execute()
    finally:
        stack.discard(key)


def _trigger_matches(a: Automation, extra: dict) -> bool:
    try:
        cfg = json.loads(a.trigger_config_json or "{}")
    except json.JSONDecodeError:
        cfg = {}
    if a.trigger_type == "status_changed":
        wanted = cfg.get("to_status_id")
        if wanted in (None, "", 0):
            return True
        try:
            wanted = int(wanted)
        except (TypeError, ValueError):
            return True
        return extra.get("new_status_id") == wanted
    if a.trigger_type == "field_changed":
        wanted = cfg.get("field_id")
        try:
            wanted = int(wanted) if wanted is not None else None
        except (TypeError, ValueError):
            return False
        if wanted is None:
            return True
        return extra.get("field_id") == wanted
    if a.trigger_type == "due_date_reached":
        try:
            days_before = int(cfg.get("days_before", 0))
        except (TypeError, ValueError):
            days_before = 0
        return extra.get("days_until_due") == days_before
    return True


# ---------------------------------------------------------------------------
# Condition evaluation
# ---------------------------------------------------------------------------


def _build_resolver(card: Card):
    """Return a function key→value that knows about custom fields and built-ins."""
    fields = {f.key: f for f in FieldDef.select().where(FieldDef.binder == card.binder_id)}
    values = {
        v.field_id: v
        for v in FieldValue.select().where(FieldValue.card == card)
    }

    def resolve(key: str) -> Any:
        if key in ("title",):
            return card.title or ""
        if key == "due_date":
            return card.due_date
        if key == "created_at":
            return card.created_at.date() if card.created_at else None
        if key == "updated_at":
            return card.updated_at.date() if card.updated_at else None
        if key == "status":
            return card.status.name if card.status_id else None
        if key == "status_id":
            return card.status_id
        if key == "assignee":
            return card.assignee.name if card.assignee_id else None
        if key == "assignee_id":
            return card.assignee_id
        fd = fields.get(key)
        if fd is None:
            raise KeyError(key)
        fv = values.get(fd.id)
        if fv is None:
            return None
        if fd.type in ("text", "textarea", "select"):
            return fv.value_text
        if fd.type == "number":
            return fv.value_num
        if fd.type == "date":
            return fv.value_date
        if fd.type == "checkbox":
            return bool(fv.value_bool) if fv.value_bool is not None else False
        if fd.type == "multi_select":
            try:
                return json.loads(fv.value_json or "[]")
            except json.JSONDecodeError:
                return []
        return None

    return resolve


def _condition_passes(a: Automation, card: Card) -> bool:
    expr = (a.condition_expr or "").strip()
    if not expr:
        return True
    try:
        result = eval_formula(expr, _build_resolver(card))
    except (FormulaError, KeyError):
        return False
    return bool(result)


# ---------------------------------------------------------------------------
# Actions
# ---------------------------------------------------------------------------


def _run_actions(a: Automation, card: Card, user: User | None) -> None:
    try:
        actions = json.loads(a.actions_json or "[]")
    except json.JSONDecodeError:
        actions = []
    if not isinstance(actions, list):
        return

    for action in actions:
        if not isinstance(action, dict):
            continue
        atype = action.get("type")
        cfg = action.get("config") or {}
        if atype == "set_status":
            _act_set_status(card, user, cfg, a)
        elif atype == "set_field":
            _act_set_field(card, user, cfg, a)
        elif atype == "set_due_offset":
            _act_set_due_offset(card, user, cfg, a)
        elif atype == "notify_assignee":
            _act_notify_assignee(card, user, cfg, a)
        elif atype == "send_email":
            _act_send_email(card, user, cfg, a)


def _record_automation_activity(
    card: Card, user: User | None, automation: Automation,
    payload: dict[str, Any],
) -> None:
    payload = dict(payload)
    payload["automation_id"] = automation.id
    payload["automation_name"] = automation.name
    Activity.create(
        card=card,
        actor=user,
        kind="automated",
        payload_json=json.dumps(payload),
    )


def _act_set_status(card: Card, user, cfg: dict, automation: Automation) -> None:
    sid = cfg.get("status_id")
    try:
        sid = int(sid)
    except (TypeError, ValueError):
        return
    try:
        new_status = Status.get((Status.id == sid) & (Status.binder == card.binder_id))
    except DoesNotExist:
        return
    if card.status_id == new_status.id:
        return
    old_id = card.status_id
    card.status = new_status
    card.updated_at = datetime.datetime.now()
    card.save(only=[Card.status, Card.updated_at])
    _record_automation_activity(card, user, automation, {
        "action": "set_status",
        "to_id": new_status.id,
        "to_name": new_status.name,
        "from_id": old_id,
    })
    # Fire downstream status_changed automations (the recursion guard prevents
    # the same automation from looping).
    fire_status_changed(card, user, old_id, new_status.id)


def _act_set_field(card: Card, user, cfg: dict, automation: Automation) -> None:
    fid = cfg.get("field_id")
    try:
        fid = int(fid)
    except (TypeError, ValueError):
        return
    try:
        field = FieldDef.get((FieldDef.id == fid) & (FieldDef.binder == card.binder_id))
    except DoesNotExist:
        return
    if field.type in ("formula", "rollup", "relation"):
        return
    value = cfg.get("value")
    fv = FieldValue.select().where(
        (FieldValue.card == card) & (FieldValue.field == field)
    ).first()
    if fv is None:
        fv = FieldValue(card=card, field=field)
    if field.type == "number":
        try:
            fv.value_num = float(value)
        except (TypeError, ValueError):
            return
    elif field.type == "date":
        try:
            fv.value_date = datetime.date.fromisoformat(str(value))
        except (TypeError, ValueError):
            return
    elif field.type == "checkbox":
        fv.value_bool = bool(value) and str(value).lower() not in ("0", "false", "")
    elif field.type == "multi_select":
        items = value if isinstance(value, list) else [value]
        fv.value_json = json.dumps([str(x) for x in items if x])
    else:
        fv.value_text = str(value) if value is not None else None
    fv.save()
    _record_automation_activity(card, user, automation, {
        "action": "set_field",
        "field_id": field.id,
        "field_name": field.name,
    })
    fire_field_changed(card, user, field)


def _act_set_due_offset(card: Card, user, cfg: dict, automation: Automation) -> None:
    days = cfg.get("days")
    try:
        days = int(days)
    except (TypeError, ValueError):
        return
    new_due = datetime.date.today() + datetime.timedelta(days=days)
    if card.due_date == new_due:
        return
    old = card.due_date
    card.due_date = new_due
    card.updated_at = datetime.datetime.now()
    card.save(only=[Card.due_date, Card.updated_at])
    _record_automation_activity(card, user, automation, {
        "action": "set_due_offset",
        "days": days,
        "to": new_due.isoformat(),
        "from": old.isoformat() if old else None,
    })


def _render_template(text: str, card: Card) -> str:
    """Replace {title}, {due_date}, etc. in plain text — best-effort.

    This is a tiny renderer; for anything richer the user should use a real
    template engine. We support the same names the condition resolver knows.
    """
    if not text:
        return ""
    resolver = _build_resolver(card)
    out: list[str] = []
    i = 0
    while i < len(text):
        c = text[i]
        if c == "{":
            j = text.find("}", i + 1)
            if j == -1:
                out.append(text[i:])
                break
            key = text[i + 1:j].strip()
            try:
                v = resolver(key)
            except KeyError:
                v = ""
            if v is None:
                v = ""
            if isinstance(v, datetime.date):
                v = v.isoformat()
            out.append(str(v))
            i = j + 1
            continue
        out.append(c)
        i += 1
    return "".join(out)


def _act_notify_assignee(card: Card, user, cfg: dict, automation: Automation) -> None:
    if card.assignee_id is None:
        return
    try:
        assignee = User.get_by_id(card.assignee_id)
    except DoesNotExist:
        return
    msg = _render_template(cfg.get("message") or "", card)
    Notification.create(
        user=assignee,
        workspace=card.binder.workspace,
        kind="automation",
        card=card,
        actor=user,
        payload_json=json.dumps({
            "automation_id": automation.id,
            "automation_name": automation.name,
            "message": msg,
        }),
    )
    _record_automation_activity(card, user, automation, {
        "action": "notify_assignee",
        "user_id": assignee.id,
    })


def _resolve_email_recipient(card: Card, raw: str) -> str | None:
    raw = (raw or "").strip()
    if not raw:
        return None
    if raw == "assignee":
        if card.assignee_id is None:
            return None
        try:
            return User.get_by_id(card.assignee_id).email
        except DoesNotExist:
            return None
    return raw


def _act_send_email(card: Card, user, cfg: dict, automation: Automation) -> None:
    to_addr = _resolve_email_recipient(card, cfg.get("to") or "")
    if not to_addr:
        return
    subject = _render_template(cfg.get("subject") or "", card)
    body = _render_template(cfg.get("body") or "", card)
    sent_via_smtp = _try_send_smtp(to_addr, subject, body)
    _record_automation_activity(card, user, automation, {
        "action": "send_email",
        "to": to_addr,
        "subject": subject,
        "sent_via_smtp": sent_via_smtp,
        # Stash the body so the activity feed can show what was sent.
        "body": body[:500],
    })


def _try_send_smtp(to_addr: str, subject: str, body: str) -> bool:
    host = os.environ.get("SMTP_HOST")
    if not host:
        return False
    port = int(os.environ.get("SMTP_PORT", "587"))
    user = os.environ.get("SMTP_USER", "")
    password = os.environ.get("SMTP_PASS", "")
    sender = os.environ.get("SMTP_FROM", user or "binders@localhost")
    msg = EmailMessage()
    msg["From"] = sender
    msg["To"] = to_addr
    msg["Subject"] = subject or "(no subject)"
    msg.set_content(body or "")
    try:
        with smtplib.SMTP(host, port, timeout=10) as s:
            s.starttls()
            if user and password:
                s.login(user, password)
            s.send_message(msg)
        return True
    except (smtplib.SMTPException, OSError):
        return False


# ---------------------------------------------------------------------------
# CRUD helpers used by routes (kept here to centralize validation)
# ---------------------------------------------------------------------------


def parse_actions(raw: str | None) -> list[dict]:
    """Parse a `actions_json` blob and drop anything malformed."""
    try:
        data = json.loads(raw or "[]")
    except json.JSONDecodeError:
        return []
    if not isinstance(data, list):
        return []
    out: list[dict] = []
    for entry in data:
        if not isinstance(entry, dict):
            continue
        atype = entry.get("type")
        if atype not in VALID_ACTION_TYPES:
            continue
        cfg = entry.get("config") if isinstance(entry.get("config"), dict) else {}
        out.append({"type": atype, "config": cfg})
    return out


def validate_condition(expr: str) -> str | None:
    """Return None on valid; otherwise an error message."""
    expr = (expr or "").strip()
    if not expr:
        return None
    from services.formulas import validate as validate_formula
    return validate_formula(expr)


def list_automations(binder) -> list[Automation]:
    return list(
        Automation.select()
        .where(Automation.binder == binder)
        .order_by(Automation.position, Automation.id)
    )

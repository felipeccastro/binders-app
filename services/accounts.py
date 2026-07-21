"""Account-enabled binders: cards as identity sources.

A binder whose ``accounts_enabled`` is ``"agent"`` or ``"client"`` turns each of
its cards into an identity source — the card gains a "Send invite" action, and
once accepted the invitee signs in as a WorkspaceMember linked back to that card
(``WorkspaceMember.card``). "agent" accounts are full members; "client" accounts
are scoped to cards related to their own card (see ``services/visibility.py``).

This module is the single place that answers "what is this card's account
state?" and "what role does an account on this binder get?".
"""

from __future__ import annotations

from typing import Any

from models import Binder, Card, Invite, WorkspaceMember

ACCOUNT_MODES = {"agent", "client"}


def binder_mode(binder: Binder) -> str:
    """The account mode for a binder, normalised to off | agent | client."""
    mode = getattr(binder, "accounts_enabled", "off") or "off"
    return mode if mode in ACCOUNT_MODES else "off"


def accounts_enabled(binder: Binder) -> bool:
    return binder_mode(binder) != "off"


def role_for_mode(mode: str) -> str:
    """Workspace role granted to an account. agent → member, client → client."""
    return "client" if mode == "client" else "member"


def account_member(card: Card) -> WorkspaceMember | None:
    """The accepted account (a membership) linked to this card, if any."""
    return WorkspaceMember.select().where(WorkspaceMember.card == card).first()


def pending_invite(card: Card) -> Invite | None:
    """The latest unaccepted invite for this card, if any."""
    return (
        Invite.select()
        .where((Invite.card == card) & (Invite.accepted == False))  # noqa: E712
        .order_by(Invite.created_at.desc())
        .first()
    )


def account_state(card: Card) -> dict[str, Any]:
    """A view-model of a card's account status for the card editor.

    status ∈ disabled (binder not account-enabled) | none (enabled, not invited)
             | invited (pending invite) | active (a member is linked).
    """
    mode = binder_mode(card.binder)
    if mode == "off":
        return {"enabled": False, "mode": "off", "status": "disabled", "email": ""}

    member = account_member(card)
    if member is not None:
        return {
            "enabled": True,
            "mode": mode,
            "status": "active",
            "member": member,
            "user": member.user,
            "email": member.user.email,
        }

    inv = pending_invite(card)
    if inv is not None:
        return {
            "enabled": True,
            "mode": mode,
            "status": "invited",
            "invite": inv,
            "email": inv.email,
        }

    return {"enabled": True, "mode": mode, "status": "none", "email": ""}

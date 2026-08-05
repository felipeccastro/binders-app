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
        return _state(mode, None, None)
    return _state(mode, account_member(card), pending_invite(card))


def account_states(cards: list[Card]) -> dict[int, dict[str, Any]]:
    """``account_state`` for many cards, in a fixed number of queries.

    The binder view inlines every card's editor, so it needs one of these per
    card — doing it card-by-card would be two queries each.
    """
    if not cards:
        return {}
    modes = {c.id: binder_mode(c.binder) for c in cards}
    live = [cid for cid, mode in modes.items() if mode != "off"]
    if not live:
        return {cid: _state("off", None, None) for cid in modes}

    members = {
        m.card_id: m
        for m in WorkspaceMember.select().where(WorkspaceMember.card.in_(live))
    }
    # Ordered oldest-first so the last write per card is the newest invite,
    # matching pending_invite()'s "latest unaccepted" rule.
    invites = {}
    for inv in (
        Invite.select()
        .where((Invite.card.in_(live)) & (Invite.accepted == False))  # noqa: E712
        .order_by(Invite.created_at)
    ):
        invites[inv.card_id] = inv

    return {
        cid: _state(mode, members.get(cid), invites.get(cid))
        for cid, mode in modes.items()
    }


def _state(mode: str, member: WorkspaceMember | None, inv: Invite | None) -> dict[str, Any]:
    if mode == "off":
        return {"enabled": False, "mode": "off", "status": "disabled", "email": ""}
    if member is not None:
        return {
            "enabled": True,
            "mode": mode,
            "status": "active",
            "member": member,
            "user": member.user,
            "email": member.user.email,
        }
    if inv is not None:
        return {
            "enabled": True,
            "mode": mode,
            "status": "invited",
            "invite": inv,
            "email": inv.email,
        }
    return {"enabled": True, "mode": mode, "status": "none", "email": ""}

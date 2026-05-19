"""Search page + command-palette result endpoint."""

from typing import Any

from flask import Blueprint, g, render_template, request, url_for
from peewee import DoesNotExist

from models import Binder, Card
from services.auth import current_user, load_workspace
from services.search import SearchHit, search


bp = Blueprint("search", __name__, url_prefix="/w/<slug>")


@bp.url_value_preprocessor
def _load(endpoint: str | None, values: dict[str, Any] | None) -> None:
    if values is None or "slug" not in values:
        return
    slug = values.pop("slug")
    load_workspace(slug)


@bp.url_defaults
def _add_slug(endpoint: str, values: dict[str, Any]) -> None:
    if hasattr(g, "workspace") and "slug" not in values:
        values["slug"] = g.workspace.slug


def _expand_hits(hits: list[SearchHit]) -> list[dict[str, Any]]:
    if not hits:
        return []
    card_ids = [h.card_id for h in hits]
    by_id: dict[int, Card] = {
        c.id: c
        for c in Card.select(Card, Binder).join(Binder).where(Card.id.in_(card_ids))
    }
    out: list[dict[str, Any]] = []
    for h in hits:
        card = by_id.get(h.card_id)
        if card is None:
            continue
        out.append({
            "card": card,
            "binder": card.binder,
            "title": h.title,
            "snippet": h.snippet,
        })
    return out


@bp.route("/search", methods=["GET"])
def show() -> Any:
    q = request.args.get("q", "").strip()
    binder_slug = request.args.get("binder", "").strip()

    binders = list(
        Binder.select()
        .where(
            (Binder.workspace == g.workspace)
            & (Binder.archived_at.is_null(True))
        )
        .order_by(Binder.position, Binder.id)
    )
    chosen_binder_id: int | None = None
    if binder_slug:
        for b in binders:
            if b.slug == binder_slug:
                chosen_binder_id = b.id
                break

    hits: list[SearchHit] = []
    if q:
        hits = search(g.workspace.id, q, binder_id=chosen_binder_id, limit=80)

    return render_template(
        "workspace/search.html",
        user=current_user(),
        workspace=g.workspace,
        role=g.workspace_role,
        q=q,
        binders=binders,
        chosen_binder=binder_slug,
        results=_expand_hits(hits),
    )


@bp.route("/palette", methods=["GET"])
def palette() -> Any:
    q = request.args.get("q", "").strip()
    binders = list(
        Binder.select()
        .where(
            (Binder.workspace == g.workspace)
            & (Binder.archived_at.is_null(True))
        )
        .order_by(Binder.position, Binder.id)
    )
    binder_matches: list[Binder] = []
    if q:
        needle = q.lower()
        binder_matches = [b for b in binders if needle in b.name.lower()][:5]
    elif binders:
        binder_matches = binders[:5]

    card_results = []
    if q:
        card_results = _expand_hits(search(g.workspace.id, q, limit=8))

    return render_template(
        "workspace/_palette_results.html",
        q=q,
        binder_matches=binder_matches,
        results=card_results,
        workspace=g.workspace,
    )

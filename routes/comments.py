"""Card comment routes."""

from typing import Any

from flask import Blueprint, abort, flash, g, redirect, request, url_for
from peewee import DoesNotExist

from models import Binder, Card, Comment
from services import visibility
from services.auth import current_user, load_workspace
from services.comments import create_comment, delete_comment
from services.urls import card_return_url


bp = Blueprint("comments", __name__, url_prefix="/w/<slug>/b/<binder_slug>/cards/<int:card_id>/comments")


@bp.url_value_preprocessor
def _load(endpoint: str | None, values: dict[str, Any] | None) -> None:
    if values is None:
        return
    slug = values.pop("slug", None)
    binder_slug = values.pop("binder_slug", None)
    if slug is None or binder_slug is None:
        abort(404)
    workspace = load_workspace(slug)
    try:
        binder = Binder.get(
            (Binder.workspace == workspace)
            & (Binder.slug == binder_slug)
            & (Binder.archived_at.is_null(True))
        )
    except DoesNotExist:
        abort(404)
    g.binder = binder


@bp.url_defaults
def _add_slugs(endpoint: str, values: dict[str, Any]) -> None:
    if hasattr(g, "workspace") and "slug" not in values:
        values["slug"] = g.workspace.slug
    if hasattr(g, "binder") and "binder_slug" not in values:
        values["binder_slug"] = g.binder.slug


def _board_url(card_id: int) -> str:
    """Back to wherever the comment was written — the binder view with the
    card's modal reopened, or the card's own page."""
    card = Card.get_or_none(Card.id == card_id)
    if card is None:
        return url_for("binder.show", slug=g.workspace.slug, binder_slug=g.binder.slug)
    return card_return_url(card)


@bp.route("/new", methods=["POST"])
def new(card_id: int) -> Any:
    try:
        card = Card.get((Card.id == card_id) & (Card.binder == g.binder))
    except DoesNotExist:
        abort(404)
    if not visibility.can_see_card(getattr(g, "workspace_member", None), card):
        abort(403)
    body = request.form.get("body", "")
    if create_comment(card, current_user(), body) is None:
        flash("Comment can't be empty.", "error")
    return redirect(_board_url(card.id))


@bp.route("/<int:comment_id>/delete", methods=["POST"])
def delete(card_id: int, comment_id: int) -> Any:
    try:
        comment = Comment.get(
            (Comment.id == comment_id) & (Comment.card == card_id)
        )
    except DoesNotExist:
        return redirect(_board_url(card_id))
    user = current_user()
    role = g.workspace_role
    if comment.author_id != (user.id if user else None) and role not in ("owner", "admin"):
        abort(403)
    delete_comment(comment)
    return redirect(_board_url(card_id))

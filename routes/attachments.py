"""Card attachment upload + delete."""

from __future__ import annotations

import mimetypes
import os
import secrets
from typing import Any

from flask import Blueprint, abort, current_app, flash, g, redirect, request, url_for
from peewee import DoesNotExist
from werkzeug.utils import secure_filename

from models import Attachment, Binder, Card
from services.activity import record as record_activity
from services.auth import current_user, load_workspace


bp = Blueprint(
    "attachments",
    __name__,
    url_prefix="/w/<slug>/b/<binder_slug>/cards/<int:card_id>/attachments",
)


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
    return url_for("binder.show") + f"?card={card_id}"


def _upload_dir(card: Card) -> str:
    root = os.path.join(
        current_app.static_folder, "uploads",
        str(card.binder.workspace_id), str(card.id),
    )
    os.makedirs(root, exist_ok=True)
    return root


def _relpath(card: Card, stored_name: str) -> str:
    return os.path.join(
        "uploads",
        str(card.binder.workspace_id),
        str(card.id),
        stored_name,
    )


@bp.route("/upload", methods=["POST"])
def upload(card_id: int) -> Any:
    try:
        card = Card.get((Card.id == card_id) & (Card.binder == g.binder))
    except DoesNotExist:
        abort(404)
    file = request.files.get("file")
    if not file or not file.filename:
        flash("Pick a file to upload.", "error")
        return redirect(_board_url(card.id))

    base = secure_filename(file.filename) or "file"
    stored_name = f"{secrets.token_hex(4)}_{base}"
    abs_dir = _upload_dir(card)
    abs_path = os.path.join(abs_dir, stored_name)
    file.save(abs_path)
    size = os.path.getsize(abs_path)
    mime, _ = mimetypes.guess_type(base)

    att = Attachment.create(
        card=card,
        filename=base,
        stored_path=_relpath(card, stored_name),
        mime=mime or "application/octet-stream",
        size=size,
        uploaded_by=current_user(),
    )
    record_activity(card, current_user(), "attached", {
        "attachment_id": att.id, "filename": base,
    })
    return redirect(_board_url(card.id))


@bp.route("/<int:attachment_id>/delete", methods=["POST"])
def delete(card_id: int, attachment_id: int) -> Any:
    try:
        att = Attachment.get(
            (Attachment.id == attachment_id) & (Attachment.card == card_id)
        )
    except DoesNotExist:
        return redirect(_board_url(card_id))
    user = current_user()
    role = g.workspace_role
    if att.uploaded_by_id != (user.id if user else None) and role not in ("owner", "admin"):
        abort(403)
    abs_path = os.path.join(current_app.static_folder, att.stored_path)
    try:
        os.unlink(abs_path)
    except OSError:
        pass
    att.delete_instance()
    return redirect(_board_url(card_id))

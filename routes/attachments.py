"""Card attachment upload + delete."""

from __future__ import annotations

import mimetypes
import os
import secrets
from typing import Any

from flask import (
    Blueprint,
    abort,
    current_app,
    flash,
    g,
    redirect,
    request,
    send_file,
    url_for,
)
from peewee import DoesNotExist
from werkzeug.utils import secure_filename

from models import Attachment, Binder, Card
from services import storage, visibility
from services.activity import record as record_activity
from services.auth import current_user, load_workspace
from services.urls import card_return_url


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
    """Back to wherever the upload came from — the binder view with the card's
    modal reopened, or the card's own page."""
    card = Card.get_or_none(Card.id == card_id)
    if card is None:
        return url_for("binder.show", slug=g.workspace.slug, binder_slug=g.binder.slug)
    return card_return_url(card)


def _upload_dir(card: Card) -> str:
    root = os.path.join(
        current_app.config["UPLOAD_FOLDER"],
        str(card.binder.workspace_id), str(card.id),
    )
    os.makedirs(root, exist_ok=True)
    return root


def _relpath(card: Card, stored_name: str) -> str:
    return os.path.join(
        str(card.binder.workspace_id),
        str(card.id),
        stored_name,
    )


_ACTIVE_EXTENSIONS = {
    ".css",
    ".htm",
    ".html",
    ".js",
    ".mjs",
    ".svg",
    ".xhtml",
    ".xml",
}


def _is_allowed_upload(filename: str) -> bool:
    _, ext = os.path.splitext(filename.lower())
    return ext not in _ACTIVE_EXTENSIONS


def _stored_abs_path(att: Attachment) -> str:
    stored = att.stored_path.replace("\\", "/")
    if stored.startswith("uploads/"):
        # Legacy attachments were stored under static/uploads. Keep them
        # readable through the authenticated download route.
        root = os.path.abspath(current_app.static_folder)
        candidate = os.path.abspath(os.path.join(root, stored))
    else:
        root = os.path.abspath(current_app.config["UPLOAD_FOLDER"])
        candidate = os.path.abspath(os.path.join(root, stored))
    if not candidate.startswith(root + os.sep):
        abort(404)
    return candidate


@bp.route("/upload", methods=["POST"])
def upload(card_id: int) -> Any:
    try:
        card = Card.get((Card.id == card_id) & (Card.binder == g.binder))
    except DoesNotExist:
        abort(404)
    if not visibility.can_see_card(getattr(g, "workspace_member", None), card):
        abort(403)
    file = request.files.get("file")
    if not file or not file.filename:
        flash("Pick a file to upload.", "error")
        return redirect(_board_url(card.id))

    base = secure_filename(file.filename) or "file"
    if not _is_allowed_upload(base):
        flash("That file type can't be uploaded.", "error")
        return redirect(_board_url(card.id))
    stored_name = f"{secrets.token_hex(16)}_{base}"
    key = _relpath(card, stored_name)
    backend = storage.default_backend()
    if backend == "b2":
        try:
            size = storage.b2_save(file, key)
        except storage.StorageNotConfigured:
            current_app.logger.exception("B2 upload failed for card %s", card.id)
            flash("Uploads are misconfigured — ask an admin to check storage settings.", "error")
            return redirect(_board_url(card.id))
    else:
        abs_dir = _upload_dir(card)
        abs_path = os.path.join(abs_dir, stored_name)
        file.save(abs_path)
        size = os.path.getsize(abs_path)
    mime, _ = mimetypes.guess_type(base)

    att = Attachment.create(
        card=card,
        filename=base,
        stored_path=key,
        storage_backend=backend,
        mime=mime or "application/octet-stream",
        size=size,
        uploaded_by=current_user(),
    )
    record_activity(card, current_user(), "attached", {
        "attachment_id": att.id, "filename": base,
    })
    return redirect(_board_url(card.id))


@bp.route("/<int:attachment_id>/download", methods=["GET"])
def download(card_id: int, attachment_id: int) -> Any:
    try:
        att = Attachment.get(
            (Attachment.id == attachment_id) & (Attachment.card == card_id)
        )
    except DoesNotExist:
        abort(404)
    if att.card.binder_id != g.binder.id:
        abort(404)
    if not visibility.can_see_card(getattr(g, "workspace_member", None), att.card):
        abort(404)
    if att.storage_backend == "b2":
        try:
            url = storage.b2_download_url(
                att.stored_path, att.filename, att.mime or "application/octet-stream"
            )
        except storage.StorageNotConfigured:
            current_app.logger.exception("B2 download failed for attachment %s", att.id)
            abort(404)
        return redirect(url)
    abs_path = _stored_abs_path(att)
    if not os.path.exists(abs_path):
        abort(404)
    return send_file(
        abs_path,
        as_attachment=True,
        download_name=att.filename,
        mimetype=att.mime or "application/octet-stream",
        max_age=0,
    )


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
    if att.storage_backend == "b2":
        storage.b2_delete(att.stored_path)
    else:
        abs_path = _stored_abs_path(att)
        try:
            os.unlink(abs_path)
        except OSError:
            pass
    att.delete_instance()
    return redirect(_board_url(card_id))

"""Chat with a local LLM, scoped to a workspace."""

from __future__ import annotations

import json
from typing import Any

from flask import (
    Blueprint,
    abort,
    flash,
    g,
    make_response,
    redirect,
    render_template,
    request,
    url_for,
)
from peewee import DoesNotExist

from models import Card, ChatMessage, ChatThread
from services.ai import OllamaError, health as ai_health, send_message
from services.auth import current_user, load_workspace


bp = Blueprint("ai", __name__, url_prefix="/w/<slug>/chat")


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


# ---------------------------------------------------------------------------
# Thread helpers
# ---------------------------------------------------------------------------


def _user_threads() -> list[ChatThread]:
    user = current_user()
    return list(
        ChatThread.select()
        .where(
            (ChatThread.workspace == g.workspace)
            & (ChatThread.owner == user)
            & (ChatThread.archived_at.is_null(True))
        )
        .order_by(ChatThread.updated_at.desc(), ChatThread.id.desc())
    )


def _get_thread(thread_id: int) -> ChatThread:
    user = current_user()
    try:
        thread = ChatThread.get(
            (ChatThread.id == thread_id)
            & (ChatThread.workspace == g.workspace)
            & (ChatThread.owner == user)
        )
    except DoesNotExist:
        abort(404)
    return thread


def _resolve_citations(message: ChatMessage) -> list[Card]:
    try:
        ids = json.loads(message.citations_json or "[]")
    except json.JSONDecodeError:
        return []
    if not ids:
        return []
    cards = list(Card.select().where(Card.id.in_(ids)))
    # Preserve original order from the citations list.
    by_id = {c.id: c for c in cards}
    return [by_id[i] for i in ids if i in by_id]


# ---------------------------------------------------------------------------
# Views
# ---------------------------------------------------------------------------


@bp.route("/", methods=["GET"])
def show() -> Any:
    """Default landing: jump to the most recent thread, or create one."""
    threads = _user_threads()
    if not threads:
        thread = ChatThread.create(workspace=g.workspace, owner=current_user())
        return redirect(url_for("ai.thread", thread_id=thread.id))
    return redirect(url_for("ai.thread", thread_id=threads[0].id))


@bp.route("/<int:thread_id>", methods=["GET"])
def thread(thread_id: int) -> Any:
    th = _get_thread(thread_id)
    messages = list(
        ChatMessage.select()
        .where(ChatMessage.thread == th)
        .order_by(ChatMessage.id)
    )
    # Pre-resolve citations so the template can render Card links inline.
    citations_by_msg = {m.id: _resolve_citations(m) for m in messages}
    resp = make_response(render_template(
        "ai/chat.html",
        nav_active="chat",
        threads=_user_threads(),
        thread=th,
        messages=messages,
        citations_by_msg=citations_by_msg,
        health=ai_health(),
    ))
    # Chat state mutates on every POST. Prevent the browser from caching or
    # prerendering a stale snapshot (Chromium speculation rules activate on
    # post-redirect navigation and would otherwise show the pre-send DOM).
    resp.headers["Cache-Control"] = "no-store"
    return resp


@bp.route("/new", methods=["POST"])
def new_thread() -> Any:
    th = ChatThread.create(workspace=g.workspace, owner=current_user())
    return redirect(url_for("ai.thread", thread_id=th.id))


@bp.route("/<int:thread_id>/delete", methods=["POST"])
def delete_thread(thread_id: int) -> Any:
    th = _get_thread(thread_id)
    th.delete_instance(recursive=True)
    return redirect(url_for("ai.show"))


@bp.route("/<int:thread_id>/message", methods=["POST"])
def send(thread_id: int) -> Any:
    th = _get_thread(thread_id)
    text = request.form.get("message", "").strip()
    if not text:
        return redirect(url_for("ai.thread", thread_id=th.id))
    try:
        send_message(th, text)
    except OllamaError as e:
        flash(str(e), "error")
    except ValueError:
        pass
    return redirect(url_for("ai.thread", thread_id=th.id))

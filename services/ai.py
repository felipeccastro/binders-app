"""LLM chat backed by a local Ollama instance.

Why Ollama: zero-cost, runs locally, simple HTTP API. Configurable via two
env vars:
  OLLAMA_HOST   default http://localhost:11434
  OLLAMA_MODEL  default llama3.2:3b

RAG: every user turn is run through the existing SQLite FTS5 index
(services/search.py) to pull a small set of relevant cards from the active
workspace. Those cards are formatted into a compact context block and sent
as a system message so the model can ground its answer in real workspace
data. Models hallucinate confidently when given no context; grounding with
FTS hits dramatically reduces fabrication for "what's the status of X" style
questions, even on a 3B-parameter model.
"""

from __future__ import annotations

import datetime
import json
import os
import re
import urllib.error
import urllib.request
from typing import Any

from models import Binder, Card, ChatMessage, ChatThread, Status
from services.search import search as fts_search


OLLAMA_HOST = os.environ.get("OLLAMA_HOST", "http://localhost:11434").rstrip("/")
OLLAMA_MODEL = os.environ.get("OLLAMA_MODEL", "mistral:latest")
CONTEXT_CARDS = 6        # halved from 12 — every extra card is ~50 prompt tokens
HISTORY_MESSAGES = 6     # halved from 12 — prior turns balloon prompt eval time
KEEP_ALIVE = "30m"       # keep the model resident in VRAM between turns
REQUEST_TIMEOUT = 180    # first request loads the model; subsequent are quick


class OllamaError(RuntimeError):
    pass


# ---------------------------------------------------------------------------
# Health
# ---------------------------------------------------------------------------


def health() -> dict[str, Any]:
    """Probe the Ollama daemon. Used to show a friendly setup screen when
    the daemon isn't running or the configured model isn't pulled."""
    try:
        req = urllib.request.Request(OLLAMA_HOST + "/api/tags")
        with urllib.request.urlopen(req, timeout=2) as r:
            payload = json.loads(r.read())
    except (urllib.error.URLError, OSError, json.JSONDecodeError) as e:
        return {
            "ok": False,
            "model_available": False,
            "models": [],
            "model": OLLAMA_MODEL,
            "host": OLLAMA_HOST,
            "error": str(e),
        }
    models = [m.get("name", "") for m in payload.get("models", [])]
    # Match exact tag (llama3.2:3b) or family (llama3.2:anything).
    family = OLLAMA_MODEL.split(":", 1)[0] + ":"
    model_available = OLLAMA_MODEL in models or any(m.startswith(family) for m in models)
    return {
        "ok": True,
        "model_available": model_available,
        "models": models,
        "model": OLLAMA_MODEL,
        "host": OLLAMA_HOST,
        "error": None,
    }


# ---------------------------------------------------------------------------
# Retrieval
# ---------------------------------------------------------------------------


_TAG_RE = re.compile(r"<[^>]+>")


def _strip_marks(s: str) -> str:
    return _TAG_RE.sub("", s or "")


def _format_card_for_context(card: Card, snippet: str) -> str:
    binder_name = card.binder.name if card.binder_id else None
    status_name = card.status.name if card.status_id else None
    assignee_name = card.assignee.name if card.assignee_id else None
    due = card.due_date.isoformat() if card.due_date else None

    meta_bits = []
    if binder_name:
        meta_bits.append(f"binder={binder_name}")
    if status_name:
        meta_bits.append(f"status={status_name}")
    if assignee_name:
        meta_bits.append(f"assignee={assignee_name}")
    if due:
        meta_bits.append(f"due={due}")

    lines = [f"[#{card.id}] {card.title or '(untitled)'}"]
    if meta_bits:
        lines.append("  " + " | ".join(meta_bits))
    excerpt = _strip_marks(snippet).strip()
    if excerpt:
        lines.append("  " + excerpt)
    return "\n".join(lines)


def _workspace_overview(workspace) -> str:
    """A compact map of the workspace: every binder, its statuses, and card
    counts per status. This goes in the prompt unconditionally so the model
    can answer structural questions ("what binders exist?", "anything in the
    Clients board?") even when FTS retrieval finds nothing relevant."""
    binders = list(
        Binder.select()
        .where(
            (Binder.workspace == workspace)
            & (Binder.archived_at.is_null(True))
        )
        .order_by(Binder.position, Binder.id)
    )
    if not binders:
        return "(this workspace has no binders yet)"

    binder_ids = [b.id for b in binders]
    statuses = list(
        Status.select()
        .where(Status.binder.in_(binder_ids))
        .order_by(Status.binder, Status.position)
    )
    statuses_by_binder: dict[int, list[Status]] = {}
    for s in statuses:
        statuses_by_binder.setdefault(s.binder_id, []).append(s)

    # Single grouped count query: rows of (binder_id, status_id, count).
    from peewee import fn

    counts: dict[tuple[int, int | None], int] = {}
    rows = (
        Card.select(Card.binder, Card.status, fn.COUNT(Card.id).alias("n"))
        .where(
            (Card.binder.in_(binder_ids))
            & (Card.archived_at.is_null(True))
        )
        .group_by(Card.binder, Card.status)
    )
    for r in rows:
        counts[(r.binder_id, r.status_id)] = r.n

    out: list[str] = []
    for b in binders:
        total = sum(n for (bid, _sid), n in counts.items() if bid == b.id)
        status_bits = []
        for s in statuses_by_binder.get(b.id, []):
            n = counts.get((b.id, s.id), 0)
            status_bits.append(f"{s.name}={n}")
        line = f"- {b.name} ({total} cards"
        if status_bits:
            line += "; " + ", ".join(status_bits)
        line += ")"
        out.append(line)
    return "\n".join(out)


def retrieve_context(workspace, query: str, *, limit: int = CONTEXT_CARDS) -> tuple[str, list[int]]:
    """Build the retrieval block. Two parts:

      1) WORKSPACE MAP — every binder + statuses + counts. Always present so
         the model knows the workspace's shape.
      2) RELEVANT CARDS — top FTS5 hits for the user's question (or a recent
         fallback when there are no hits).

    Returns (formatted_block, cited_card_ids).
    """
    overview = _workspace_overview(workspace)

    hits = fts_search(workspace.id, query, limit=limit)
    cards_by_id: dict[int, Card] = {}
    snippets_by_id: dict[int, str] = {}

    if hits:
        ids = [h.card_id for h in hits]
        cards_by_id = {
            c.id: c
            for c in Card.select().where(Card.id.in_(ids))
        }
        snippets_by_id = {h.card_id: h.snippet for h in hits}
        ordered_ids = [h.card_id for h in hits if h.card_id in cards_by_id]
    else:
        recent = list(
            Card.select()
            .join(Binder)
            .where(
                (Binder.workspace == workspace)
                & (Card.archived_at.is_null(True))
            )
            .order_by(Card.updated_at.desc())
            .limit(limit)
        )
        for c in recent:
            cards_by_id[c.id] = c
        ordered_ids = [c.id for c in recent]

    cards_block = (
        "\n".join(
            _format_card_for_context(cards_by_id[cid], snippets_by_id.get(cid, ""))
            for cid in ordered_ids
        )
        if ordered_ids
        else "(no card matched the query)"
    )

    block = (
        "WORKSPACE MAP (binders + statuses with current card counts):\n"
        + overview
        + "\n\nRELEVANT CARDS (top FTS matches for the latest user question):\n"
        + cards_block
    )
    return block, ordered_ids


# ---------------------------------------------------------------------------
# Chat
# ---------------------------------------------------------------------------


SYSTEM_PROMPT = """You are an assistant embedded in a workspace-management app called Binders. \
The user organises work into Binders (boards/collections), each containing Cards (tasks/records) with statuses, assignees, due dates, and custom fields.

Every user turn ships with a CONTEXT block describing the workspace. It has two parts:
  1. WORKSPACE MAP — the complete list of binders in the workspace, with their statuses and card counts. Treat this as ground truth for what exists.
  2. RELEVANT CARDS — a few cards retrieved by keyword search for the user's specific question. These are the cards you can quote and cite.

Rules:
- Never claim a binder doesn't exist if it's listed in the WORKSPACE MAP. If the user asks about a binder you can see by name, acknowledge it.
- Reference cards inline as [#id] (e.g. "[#42] is overdue") so the user can click through.
- If a specific answer isn't in the RELEVANT CARDS, say what you can see (counts from the map) and offer to dig further if the user names a card/binder.
- Keep replies tight: a short paragraph or a few bullet points unless the user asks for more."""


def _build_messages(thread: ChatThread, user_text: str, context_block: str) -> list[dict]:
    """Build the messages array for /api/chat. Includes a system prompt with
    the retrieved context, a rolling window of prior messages, and the new
    user turn."""
    workspace = thread.workspace
    system = (
        SYSTEM_PROMPT
        + f"\n\nWorkspace: {workspace.name}"
        + "\n\nCONTEXT (top cards matching the latest user question):\n"
        + context_block
    )
    history = list(
        ChatMessage.select()
        .where((ChatMessage.thread == thread) & (ChatMessage.role.in_(["user", "assistant"])))
        .order_by(ChatMessage.id.desc())
        .limit(HISTORY_MESSAGES)
    )[::-1]

    messages: list[dict] = [{"role": "system", "content": system}]
    for m in history:
        messages.append({"role": m.role, "content": m.content})
    messages.append({"role": "user", "content": user_text})
    return messages


def _call_ollama(messages: list[dict]) -> str:
    payload = json.dumps({
        "model": OLLAMA_MODEL,
        "messages": messages,
        "stream": False,
        "keep_alive": KEEP_ALIVE,
        # num_predict caps output tokens — chat replies should be short, and
        # uncapped generation is the biggest contributor to per-turn latency.
        "options": {"temperature": 0.3, "num_predict": 400},
    }).encode("utf-8")
    req = urllib.request.Request(
        OLLAMA_HOST + "/api/chat",
        data=payload,
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=REQUEST_TIMEOUT) as r:
            data = json.loads(r.read())
    except urllib.error.HTTPError as e:
        body = ""
        try:
            body = e.read().decode("utf-8", errors="replace")
        except Exception:
            pass
        raise OllamaError(f"Ollama HTTP {e.code}: {body[:300] or e.reason}")
    except urllib.error.URLError as e:
        raise OllamaError(
            f"Couldn't reach Ollama at {OLLAMA_HOST}. Is the daemon running? ({e.reason})"
        )
    except (OSError, json.JSONDecodeError) as e:
        raise OllamaError(f"Ollama error: {e}")

    msg = (data.get("message") or {}).get("content", "").strip()
    if not msg:
        raise OllamaError("Ollama returned an empty response.")
    return msg


def send_message(thread: ChatThread, user_text: str) -> tuple[ChatMessage, ChatMessage]:
    """Persist a user turn, run RAG retrieval, call Ollama, persist the
    assistant turn. Returns (user_msg, assistant_msg)."""
    user_text = user_text.strip()
    if not user_text:
        raise ValueError("empty message")

    user_msg = ChatMessage.create(thread=thread, role="user", content=user_text)

    context_block, cited_ids = retrieve_context(thread.workspace, user_text)
    messages = _build_messages(thread, user_text, context_block)

    try:
        assistant_text = _call_ollama(messages)
    except OllamaError:
        # Don't leave the user's message dangling without a reply — but the
        # caller will surface the error to the UI. Drop the user msg so the
        # thread stays clean for a retry.
        user_msg.delete_instance()
        raise

    assistant_msg = ChatMessage.create(
        thread=thread,
        role="assistant",
        content=assistant_text,
        citations_json=json.dumps(cited_ids),
    )

    thread.updated_at = datetime.datetime.now()
    if (thread.title or "").strip().lower() in ("", "new chat"):
        thread.title = user_text[:60]
    thread.save()

    return user_msg, assistant_msg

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

from models import Binder, Card, ChatMessage, ChatThread
from services.search import search as fts_search


OLLAMA_HOST = os.environ.get("OLLAMA_HOST", "http://localhost:11434").rstrip("/")
OLLAMA_MODEL = os.environ.get("OLLAMA_MODEL", "llama3:latest")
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


def retrieve_context(workspace, query: str, *, limit: int = CONTEXT_CARDS) -> tuple[str, list[int]]:
    """FTS5-based retrieval. Returns (formatted_block, cited_card_ids).

    Falls back to a small batch of recently-updated cards when the query
    produces no hits, so the model still has something concrete to look at
    for chit-chat questions like "give me an overview."
    """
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
        # Fallback: recently-updated cards in the workspace.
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

    if not ordered_ids:
        return "(no cards in this workspace yet)", []

    blocks = [_format_card_for_context(cards_by_id[cid], snippets_by_id.get(cid, "")) for cid in ordered_ids]
    return "\n".join(blocks), ordered_ids


# ---------------------------------------------------------------------------
# Chat
# ---------------------------------------------------------------------------


SYSTEM_PROMPT = """You are an assistant embedded in a workspace-management app called Binders. \
The user organises work into Binders (collections), each containing Cards (tasks/records) with statuses, assignees, due dates, and custom fields.

When the user asks a question, you'll receive a set of relevant Cards as a CONTEXT block. Ground your answer in that context. \
Reference cards inline as [#id] (e.g. "[#42] is overdue") so the user can click through. \
If the context doesn't contain the answer, say so plainly — do not invent card IDs, titles, or facts. \
Keep replies tight: a short paragraph or a few bullet points unless the user asks for more."""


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

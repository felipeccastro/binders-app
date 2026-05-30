"""LLM chat with pluggable backend.

Two backends:
  - OpenAI cloud (default when OPENAI_API_KEY is set). Fast, no local
    resources, costs per-token. Configurable via OPENAI_MODEL (default
    gpt-4o-mini) and OPENAI_BASE_URL.
  - Local Ollama (fallback). Free, runs on the user's machine.
    Configurable via OLLAMA_HOST / OLLAMA_MODEL.

RAG: every user turn is run through the existing SQLite FTS5 index
(services/search.py) and prefixed with a WORKSPACE MAP of all binders.
Grounding in real workspace data dramatically reduces fabrication.
"""

from __future__ import annotations

import datetime
import json
import os
import re
import ssl
import urllib.error
import urllib.request
from typing import Any

try:
    import certifi
    # Python.org installs on macOS ship without a system CA bundle, so
    # urlopen() against api.openai.com fails with CERTIFICATE_VERIFY_FAILED.
    # certifi is widely pre-installed (it's pulled in by requests, pip, etc.)
    # and gives us a portable bundle that just works.
    _SSL_CTX: ssl.SSLContext | None = ssl.create_default_context(cafile=certifi.where())
except ImportError:
    _SSL_CTX = None

from models import Binder, Card, CardLink, ChatMessage, ChatThread, FieldDef, FieldValue, Status, User
from services.search import search as fts_search


CONTEXT_CARDS = 6        # FTS hits per turn
HISTORY_MESSAGES = 6     # rolling window of past messages
KEEP_ALIVE = "30m"       # Ollama: keep model resident between turns
REQUEST_TIMEOUT = 180


def _openai_key() -> str | None:
    """Re-read on each call so a freshly-edited .env is picked up via auto-reload."""
    return os.environ.get("OPENAI_API_KEY") or None


def backend() -> str:
    return "openai" if _openai_key() else "ollama"


OPENAI_BASE_URL = os.environ.get("OPENAI_BASE_URL", "https://api.openai.com/v1").rstrip("/")
OPENAI_MODEL = os.environ.get("OPENAI_MODEL", "gpt-4o-mini")

OLLAMA_HOST = os.environ.get("OLLAMA_HOST", "http://localhost:11434").rstrip("/")
OLLAMA_MODEL = os.environ.get("OLLAMA_MODEL", "mistral:latest")


class LLMError(RuntimeError):
    """Raised when either backend fails. The route surfaces the message."""

# Back-compat alias — older callers/tests imported OllamaError.
OllamaError = LLMError


# ---------------------------------------------------------------------------
# Health
# ---------------------------------------------------------------------------


def _ollama_health() -> dict[str, Any]:
    try:
        req = urllib.request.Request(OLLAMA_HOST + "/api/tags")
        with urllib.request.urlopen(req, timeout=2) as r:
            payload = json.loads(r.read())
    except (urllib.error.URLError, OSError, json.JSONDecodeError) as e:
        return {
            "backend": "ollama",
            "ok": False,
            "model_available": False,
            "models": [],
            "model": OLLAMA_MODEL,
            "host": OLLAMA_HOST,
            "error": str(e),
        }
    models = [m.get("name", "") for m in payload.get("models", [])]
    family = OLLAMA_MODEL.split(":", 1)[0] + ":"
    model_available = OLLAMA_MODEL in models or any(m.startswith(family) for m in models)
    return {
        "backend": "ollama",
        "ok": True,
        "model_available": model_available,
        "models": models,
        "model": OLLAMA_MODEL,
        "host": OLLAMA_HOST,
        "error": None,
    }


def health() -> dict[str, Any]:
    """For the chat page setup panel. We don't ping OpenAI here (rate limits
    + cost); presence of the key is enough — actual auth errors surface on
    the first send."""
    if _openai_key():
        return {
            "backend": "openai",
            "ok": True,
            "model_available": True,
            "models": [],
            "model": OPENAI_MODEL,
            "host": OPENAI_BASE_URL,
            "error": None,
        }
    return _ollama_health()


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
  2. RELEVANT CARDS — a few cards retrieved by keyword search for the user's specific question.

When the CONTEXT isn't enough, CALL TOOLS to drill in — don't apologize and stop. You have:
  - list_cards_in_binder(binder_name, status_name?): the actual cards in a named binder.
  - get_card(card_id): full body, custom fields, and linked cards for one card.
  - search_cards(query, limit?): another keyword search if a specific name appears in the question that wasn't in CONTEXT.

Use the tools proactively. Examples:
  - "What's in the Support binder?" → list_cards_in_binder("Support").
  - "Anything for Iguassu Tours?" → search_cards("Iguassu Tours"), then get_card on hits as needed.
  - "Tell me more about [#42]." → get_card(42).

Rules:
- Never claim a binder doesn't exist if it's listed in the WORKSPACE MAP.
- Reference cards inline as [#id] (e.g. "[#42] is overdue") so the user can click through.
- After tool calls, ground your answer in what the tools returned — not in vague pre-knowledge.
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


def _http_json(
    url: str, *, payload: dict, headers: dict[str, str] | None = None
) -> dict:
    body = json.dumps(payload).encode("utf-8")
    hdrs = {"Content-Type": "application/json"}
    if headers:
        hdrs.update(headers)
    req = urllib.request.Request(url, data=body, headers=hdrs, method="POST")
    try:
        with urllib.request.urlopen(
            req, timeout=REQUEST_TIMEOUT, context=_SSL_CTX
        ) as r:
            return json.loads(r.read())
    except urllib.error.HTTPError as e:
        err_body = ""
        try:
            err_body = e.read().decode("utf-8", errors="replace")
        except Exception:
            pass
        raise LLMError(f"HTTP {e.code}: {err_body[:400] or e.reason}")
    except urllib.error.URLError as e:
        raise LLMError(f"Network error reaching {url}: {e.reason}")
    except (OSError, json.JSONDecodeError) as e:
        raise LLMError(f"LLM error: {e}")


def _call_ollama(messages: list[dict]) -> str:
    data = _http_json(
        OLLAMA_HOST + "/api/chat",
        payload={
            "model": OLLAMA_MODEL,
            "messages": messages,
            "stream": False,
            "keep_alive": KEEP_ALIVE,
            "options": {"temperature": 0.3, "num_predict": 400},
        },
    )
    msg = (data.get("message") or {}).get("content", "").strip()
    if not msg:
        raise LLMError("Ollama returned an empty response.")
    return msg


# ---------------------------------------------------------------------------
# Tools (OpenAI function calling)
# ---------------------------------------------------------------------------
#
# The initial WORKSPACE MAP + RELEVANT CARDS retrieval is enough for broad
# questions, but for any "give me the actual cards in the Support binder" or
# "what's inside [#42]" follow-up the model needs to drill in. We expose
# three read-only tools the model can invoke; each is workspace-scoped so it
# can't leak cross-tenant data.

TOOLS_SCHEMA: list[dict] = [
    {
        "type": "function",
        "function": {
            "name": "list_cards_in_binder",
            "description": (
                "List cards in a binder of the current workspace. Use this "
                "when the user asks about contents of a specific binder by "
                "name (e.g. 'show me the Support tickets' or 'what's in "
                "Clients?'). Returns up to 40 cards with id, title, status, "
                "assignee, due date, created_at, updated_at, AND each card's "
                "custom field values + outgoing relation links (e.g. the "
                "Client linked to each Support ticket). Also returns "
                "fields_schema for the binder so you know which fields exist. "
                "Use this to aggregate by field — e.g. 'which client has the "
                "most open tickets' = list_cards_in_binder('Support'), then "
                "group by the Client relation."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "binder_name": {
                        "type": "string",
                        "description": "Name of the binder (case-insensitive, partial match allowed).",
                    },
                    "status_name": {
                        "type": "string",
                        "description": "Optional: filter to one status by name.",
                    },
                },
                "required": ["binder_name"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "get_card",
            "description": (
                "Fetch full details for one card by id: description, custom "
                "field values, and any linked cards. Use this when you have "
                "a card id (e.g. from list_cards_in_binder or a [#id] "
                "reference) and need its body or relationships."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "card_id": {"type": "integer"},
                },
                "required": ["card_id"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "search_cards",
            "description": (
                "Keyword-search the workspace's cards (full-text over titles, "
                "descriptions, and comments). Use this when the user's question "
                "names something specific that wasn't already in CONTEXT — e.g. "
                "a client name, a feature, or a term. Hits include custom "
                "field values and outgoing relation links per card."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "query": {"type": "string"},
                    "limit": {"type": "integer", "description": "Default 10, max 30."},
                },
                "required": ["query"],
            },
        },
    },
]


MAX_TOOL_ROUNDTRIPS = 4  # cap the agent loop so a confused model can't burn budget


def _find_binder_by_name(workspace, name: str) -> Binder | None:
    name = (name or "").strip().lower()
    if not name:
        return None
    binders = list(
        Binder.select().where(
            (Binder.workspace == workspace)
            & (Binder.archived_at.is_null(True))
        )
    )
    # Exact (case-insensitive) match first; fall back to substring.
    for b in binders:
        if b.name.lower() == name:
            return b
    for b in binders:
        if name in b.name.lower():
            return b
    return None


def _summarize_card(c: Card, *, fields: list[dict] | None = None) -> dict:
    row = {
        "id": c.id,
        "title": c.title,
        "binder": c.binder.name if c.binder_id else None,
        "status": c.status.name if c.status_id else None,
        "assignee": c.assignee.name if c.assignee_id else None,
        "due_date": c.due_date.isoformat() if c.due_date else None,
        "created_at": c.created_at.isoformat() if c.created_at else None,
        "updated_at": c.updated_at.isoformat() if c.updated_at else None,
    }
    if fields:
        row["fields"] = fields
    return row


def _load_fields_for_cards(card_ids: list[int]) -> dict[int, list[dict]]:
    """Batch-load custom field values + outgoing relations for a set of cards.
    Returns {card_id: [{name, type, value}, ...]}. Relation values are lists
    of {id, title} so the model can aggregate by linked entity (e.g. count
    tickets per client) without an N+1 of get_card calls."""
    if not card_ids:
        return {}

    cards = list(Card.select(Card.id, Card.binder).where(Card.id.in_(card_ids)))
    binder_ids = list({c.binder_id for c in cards})
    fdefs = {f.id: f for f in FieldDef.select().where(FieldDef.binder.in_(binder_ids))}

    fvs = list(FieldValue.select().where(FieldValue.card.in_(card_ids)))
    out_links = list(CardLink.select().where(CardLink.from_card.in_(card_ids)))

    linked_ids = list({l.to_card_id for l in out_links})
    linked_cards = (
        {c.id: c for c in Card.select(Card.id, Card.title).where(Card.id.in_(linked_ids))}
        if linked_ids
        else {}
    )

    result: dict[int, list[dict]] = {cid: [] for cid in card_ids}

    for fv in fvs:
        fd = fdefs.get(fv.field_id)
        if not fd:
            continue
        if fd.type == "number":
            val = fv.value_num
        elif fd.type == "date":
            val = fv.value_date.isoformat() if fv.value_date else None
        elif fd.type == "checkbox":
            val = fv.value_bool
        elif fd.type == "multi_select" and fv.value_json:
            try:
                val = json.loads(fv.value_json)
            except json.JSONDecodeError:
                val = fv.value_json
        else:
            val = fv.value_text
        if val is None or val == "" or val == []:
            continue
        result.setdefault(fv.card_id, []).append({"name": fd.name, "type": fd.type, "value": val})

    by_card_field: dict[tuple[int, int], list[int]] = {}
    for l in out_links:
        by_card_field.setdefault((l.from_card_id, l.field_id), []).append(l.to_card_id)
    for (card_id, field_id), tos in by_card_field.items():
        fd = fdefs.get(field_id)
        if not fd:
            continue
        targets = [
            {"id": linked_cards[tid].id, "title": linked_cards[tid].title}
            for tid in tos
            if tid in linked_cards
        ]
        if targets:
            result.setdefault(card_id, []).append(
                {"name": fd.name, "type": "relation", "value": targets}
            )

    return result


_B64_IMG_RE = re.compile(r'<img[^>]+src="data:image/[^"]+"[^>]*>', re.IGNORECASE)
_DESC_MAX_CHARS = 2000


def _clean_description(raw: str | None) -> str:
    """Strip inline base64 images and cap length. Description bodies can hold
    pasted images that are tens of KB of base64 — useless to a language model
    and a massive token tax. Anything beyond _DESC_MAX_CHARS gets truncated."""
    if not raw:
        return ""
    cleaned = _B64_IMG_RE.sub("[image]", raw)
    if len(cleaned) > _DESC_MAX_CHARS:
        cleaned = cleaned[:_DESC_MAX_CHARS] + "… [truncated]"
    return cleaned


def _tool_list_cards_in_binder(workspace, *, binder_name: str, status_name: str | None = None) -> dict:
    b = _find_binder_by_name(workspace, binder_name)
    if b is None:
        return {"error": f"No binder named {binder_name!r} in this workspace."}
    q = Card.select().where(
        (Card.binder == b) & (Card.archived_at.is_null(True))
    )
    if status_name:
        try:
            s = Status.get((Status.binder == b) & (Status.name ** status_name))
            q = q.where(Card.status == s)
        except Status.DoesNotExist:
            return {
                "binder": b.name,
                "error": f"No status named {status_name!r} in binder {b.name!r}.",
            }
    cards = list(q.order_by(Card.position, Card.id).limit(40))
    fields_by_card = _load_fields_for_cards([c.id for c in cards])
    schema = [
        {"name": f.name, "type": f.type}
        for f in FieldDef.select().where(FieldDef.binder == b).order_by(FieldDef.position)
    ]
    return {
        "binder": b.name,
        "count": len(cards),
        "fields_schema": schema,
        "cards": [_summarize_card(c, fields=fields_by_card.get(c.id)) for c in cards],
    }


def _tool_get_card(workspace, *, card_id: int) -> dict:
    try:
        card = (
            Card.select()
            .join(Binder)
            .where(
                (Card.id == card_id)
                & (Binder.workspace == workspace)
                & (Card.archived_at.is_null(True))
            )
            .get()
        )
    except Card.DoesNotExist:
        return {"error": f"No card #{card_id} in this workspace."}

    # Custom field values
    fields: list[dict] = []
    fdefs = {f.id: f for f in FieldDef.select().where(FieldDef.binder == card.binder_id)}
    for fv in FieldValue.select().where(FieldValue.card == card):
        fd = fdefs.get(fv.field_id)
        if not fd:
            continue
        if fd.type == "number":
            val = fv.value_num
        elif fd.type == "date":
            val = fv.value_date.isoformat() if fv.value_date else None
        elif fd.type == "checkbox":
            val = fv.value_bool
        elif fd.type == "multi_select" and fv.value_json:
            try:
                val = json.loads(fv.value_json)
            except json.JSONDecodeError:
                val = fv.value_json
        else:
            val = fv.value_text
        fields.append({"name": fd.name, "type": fd.type, "value": val})

    # Two simple queries for relations beats a fancy join with column aliasing.
    out_link_rows = list(CardLink.select().where(CardLink.from_card == card))
    in_link_rows = list(CardLink.select().where(CardLink.to_card == card))
    out_ids = [r.to_card_id for r in out_link_rows]
    in_ids = [r.from_card_id for r in in_link_rows]
    linked_card_map = {
        c.id: c
        for c in Card.select().where(Card.id.in_(out_ids + in_ids))
    } if (out_ids or in_ids) else {}

    def _link_row(c: Card) -> dict:
        return {"id": c.id, "title": c.title, "binder": c.binder.name if c.binder_id else None}

    return {
        "id": card.id,
        "title": card.title,
        "binder": card.binder.name,
        "status": card.status.name if card.status_id else None,
        "assignee": card.assignee.name if card.assignee_id else None,
        "due_date": card.due_date.isoformat() if card.due_date else None,
        "created_at": card.created_at.isoformat() if card.created_at else None,
        "updated_at": card.updated_at.isoformat() if card.updated_at else None,
        "description": _clean_description(card.description_md),
        "fields": fields,
        "linked_out": [_link_row(linked_card_map[i]) for i in out_ids if i in linked_card_map],
        "linked_in": [_link_row(linked_card_map[i]) for i in in_ids if i in linked_card_map],
    }


def _tool_search_cards(workspace, *, query: str, limit: int = 10) -> dict:
    limit = max(1, min(int(limit or 10), 30))
    hits = fts_search(workspace.id, query, limit=limit)
    if not hits:
        return {"query": query, "hits": []}
    ids = [h.card_id for h in hits]
    cards_by_id = {c.id: c for c in Card.select().where(Card.id.in_(ids))}
    fields_by_card = _load_fields_for_cards(list(cards_by_id.keys()))
    out = []
    for h in hits:
        c = cards_by_id.get(h.card_id)
        if not c:
            continue
        row = _summarize_card(c, fields=fields_by_card.get(c.id))
        row["snippet"] = _strip_marks(h.snippet)
        out.append(row)
    return {"query": query, "hits": out}


def _execute_tool(workspace, name: str, args: dict) -> tuple[dict, list[int]]:
    """Run a tool and return (result, card_ids_touched). The touched ids feed
    the citations chips on the assistant turn."""
    try:
        if name == "list_cards_in_binder":
            result = _tool_list_cards_in_binder(workspace, **args)
            ids = [c["id"] for c in result.get("cards", [])]
            return result, ids
        if name == "get_card":
            result = _tool_get_card(workspace, **args)
            ids = [result["id"]] if "id" in result else []
            return result, ids
        if name == "search_cards":
            result = _tool_search_cards(workspace, **args)
            ids = [h["id"] for h in result.get("hits", [])]
            return result, ids
    except TypeError as e:
        # Bad arguments from the model — return as a tool error so it can retry.
        return {"error": f"Bad arguments to {name}: {e}"}, []
    return {"error": f"Unknown tool: {name}"}, []


# ---------------------------------------------------------------------------
# OpenAI agent loop
# ---------------------------------------------------------------------------


def _call_openai(messages: list[dict], *, workspace) -> tuple[str, list[int]]:
    """Run the OpenAI chat completion with tool calling enabled. Returns
    (final_text, touched_card_ids). Loops up to MAX_TOOL_ROUNDTRIPS times so
    the model can chain lookups, then forces a final answer."""
    key = _openai_key()
    if not key:
        raise LLMError("OPENAI_API_KEY is not set.")

    convo = list(messages)
    touched_ids: list[int] = []

    for round_idx in range(MAX_TOOL_ROUNDTRIPS + 1):
        # On the final round, drop the tools so the model is forced to answer
        # from what it already gathered instead of looping forever.
        payload: dict = {
            "model": OPENAI_MODEL,
            "messages": convo,
            "temperature": 0.3,
            "max_tokens": 700,
        }
        if round_idx < MAX_TOOL_ROUNDTRIPS:
            payload["tools"] = TOOLS_SCHEMA
            payload["tool_choice"] = "auto"

        data = _http_json(
            OPENAI_BASE_URL + "/chat/completions",
            payload=payload,
            headers={"Authorization": f"Bearer {key}"},
        )
        choices = data.get("choices") or []
        if not choices:
            raise LLMError(f"OpenAI returned no choices: {data}")
        msg = choices[0].get("message") or {}
        tool_calls = msg.get("tool_calls") or []

        if not tool_calls:
            text = (msg.get("content") or "").strip()
            if not text:
                raise LLMError("OpenAI returned an empty response.")
            return text, touched_ids

        # Append the assistant turn (with tool_calls) verbatim — required by
        # the API so the follow-up "tool" messages have something to attach to.
        convo.append({
            "role": "assistant",
            "content": msg.get("content") or "",
            "tool_calls": tool_calls,
        })

        for tc in tool_calls:
            fn = tc.get("function") or {}
            name = fn.get("name", "")
            raw_args = fn.get("arguments") or "{}"
            try:
                args = json.loads(raw_args)
            except json.JSONDecodeError:
                args = {}
            result, ids = _execute_tool(workspace, name, args if isinstance(args, dict) else {})
            touched_ids.extend(ids)
            convo.append({
                "role": "tool",
                "tool_call_id": tc.get("id"),
                "content": json.dumps(result, ensure_ascii=False),
            })

    raise LLMError("Tool loop exceeded — the model never produced a final answer.")


def _call_llm(messages: list[dict], *, workspace) -> tuple[str, list[int]]:
    """Returns (text, extra_card_ids_touched_via_tools)."""
    if _openai_key():
        return _call_openai(messages, workspace=workspace)
    # Ollama path: no tool calls in v1, just text.
    return _call_ollama(messages), []


def send_message(thread: ChatThread, user_text: str) -> tuple[ChatMessage, ChatMessage]:
    """Persist a user turn, run RAG retrieval, call the active LLM backend,
    persist the assistant turn. Returns (user_msg, assistant_msg)."""
    user_text = user_text.strip()
    if not user_text:
        raise ValueError("empty message")

    user_msg = ChatMessage.create(thread=thread, role="user", content=user_text)

    context_block, cited_ids = retrieve_context(thread.workspace, user_text)
    messages = _build_messages(thread, user_text, context_block)

    try:
        assistant_text, tool_touched = _call_llm(messages, workspace=thread.workspace)
    except LLMError:
        # Don't leave the user's message dangling without a reply — but the
        # caller will surface the error to the UI. Drop the user msg so the
        # thread stays clean for a retry.
        user_msg.delete_instance()
        raise

    # Citations: only cards the assistant actually engaged with — tools it
    # called and ids it referenced in the reply via [#id]. The FTS hits
    # from initial retrieval are context, not citations; including them
    # made every turn show the same chips regardless of the answer.
    mentioned_ids = {int(m) for m in re.findall(r"\[#(\d+)\]", assistant_text)}
    seen: set[int] = set()
    combined: list[int] = []
    for cid in list(tool_touched) + sorted(mentioned_ids):
        if cid in seen:
            continue
        seen.add(cid)
        combined.append(cid)

    assistant_msg = ChatMessage.create(
        thread=thread,
        role="assistant",
        content=assistant_text,
        citations_json=json.dumps(combined[:20]),
    )

    thread.updated_at = datetime.datetime.now()
    if (thread.title or "").strip().lower() in ("", "new chat"):
        thread.title = user_text[:60]
    thread.save()

    return user_msg, assistant_msg

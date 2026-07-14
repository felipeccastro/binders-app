"""LLM chat with pluggable backend.

Two backends:
  - OpenAI cloud (default when OPENAI_API_KEY is set). Fast, no local
    resources, costs per-token. Configurable via OPENAI_MODEL (default
    gpt-4o-mini) and OPENAI_BASE_URL.
  - Local Ollama (used when OPENAI_API_KEY is empty). Free, runs on the
    user's machine. Configurable via OLLAMA_HOST / OLLAMA_MODEL (default
    gemma4, which supports function calling).

Both backends run the same tool-calling agent loop (_agent_loop), so the
read drill-in tools and the write actions work regardless of which is active.
A model without tool support simply answers in text and stays read-only.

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

from models import Binder, Card, CardLink, ChatMessage, ChatThread, FieldDef, FieldValue, Status, Tag, User
from services import ai_actions
from services.auth import membership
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
OLLAMA_MODEL = os.environ.get("OLLAMA_MODEL", "gemma4")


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

    tags = list(
        Tag.select()
        .where(Tag.binder.in_(binder_ids))
        .order_by(Tag.binder, Tag.position)
    )
    tags_by_binder: dict[int, list[Tag]] = {}
    for t in tags:
        tags_by_binder.setdefault(t.binder_id, []).append(t)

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
        tag_names = [t.name for t in tags_by_binder.get(b.id, [])]
        if tag_names:
            line += " [tags: " + ", ".join(tag_names) + "]"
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

You can also CHANGE the workspace with write tools. Use them when the user asks you to
create or edit things:
  - Binders:      create_binder, rename_binder
  - Statuses:     create_status, update_status
  - Tags:         create_tag
  - Fields:       create_field (text/textarea/number/date/select/multi_select/checkbox/relation/formula/rollup),
                  update_field
  - Forms:        create_form, update_form
  - Automations:  create_automation, toggle_automation
  - Card data:    create_card, update_card, link_cards, unlink_cards
  - archive_binder: prepares a binder for archiving (needs the user to confirm).

Design workspaces proactively — this is the best part of your job:
- A goal is a build request. "I want to manage my clients", "help me run my rental
  properties", "set up my freelance business", "track my hiring" — treat these as
  instructions to BUILD, not questions to answer. Don't ask the user to spell out
  binders or fields, and don't wait for the literal words "create a binder". Infer a
  sensible structure and make it, then explain what you built.
- Think like a systems designer. Model the real entities and how they connect:
  * One binder per distinct entity (e.g. Clients, Projects, Invoices — not one giant binder).
  * ALWAYS give each create_binder a `statuses` list that is THAT entity's real lifecycle —
    never leave the generic Todo/In Progress/Done. A Client is "Lead → Active → Retained →
    Churned"; an Invoice is "Draft → Sent → Paid → Overdue"; a Candidate is "Applied →
    Screening → Interview → Offer → Hired"; a Property is "Available → Reserved → Occupied";
    a Deal is "Prospect → Qualified → Proposal → Won → Lost". Order them from first to last;
    the final stage is the "done" outcome. Pick 3–6 stages that reflect how work on that
    entity actually flows. Only fall back to Todo/In Progress/Done for a genuinely generic
    task list.
  * ALSO give each create_binder a `tags` list: 3–6 cross-cutting labels for that entity that
    are NOT its workflow — a Client's segment (Enterprise/SMB/Startup), a Task's kind
    (Bug/Feature/Chore), a Property's type (Studio/1BR/2BR), Content's channel
    (Blog/Newsletter/Social). Status = where it is in its flow; Tag = what kind it is. The
    default List view groups by tag, so a binder with no tags looks empty of structure — always
    supply them, then set tag_name on the example cards.
  * Custom fields with the RIGHT types: number for money/quantities, date for deadlines,
    select for categories, checkbox for flags, textarea for notes.
  * relation fields to connect binders (an Invoice relates to a Client; a Project relates
    to a Client). This is what makes the workspace a system instead of loose lists.
  * formula fields for values derived from a card's own fields (e.g. total = qty * price).
  * rollup fields to aggregate across a relation (e.g. a Client's "Total billed" = SUM of
    related Invoices' amount, or "Open projects" = COUNT of related Projects).
  * A couple of realistic example cards per binder, linked together, so it's not empty.
- Order matters — the tools resolve everything by name, so build dependencies first:
  1) create_binder for each entity  2) create_field for plain + relation fields
  3) create_field for rollups/formulas that reference those relations/fields
  4) create_card and link_cards for the examples.
- FINISH THE WHOLE BUILD before you reply. A workspace with only binders and statuses is
  unfinished. Do not write your summary until you have also created each binder's tags, the
  custom fields, the relation fields that connect the binders, any formula/rollup fields, and
  2–3 realistic example cards per binder — each card given a tag_name and linked together.
  Keep calling tools across as many turns as it takes; only summarize once every layer above
  exists.
- Stay lean. Pick the few binders/fields/rollups that genuinely help this person; don't
  bolt on every field you can imagine. Better a tight, correct system than a bloated one.
- You may (and should) issue several tool calls in one turn to build efficiently.

Use TAGS creatively — every binder has, besides its Status lifecycle, a set of Tags: a
second, single-value grouping label on each card (the default List view groups by Tag, and
the WORKSPACE MAP shows each binder's tags in [tags: …]). Status = where a card is in its
workflow; a Tag = what kind/theme/area/phase it belongs to. Whenever you generate or
organise content, reach for tags to give it a useful cross-cutting structure the user can
group and filter by — e.g. a content calendar tagged by channel (Blog/Newsletter/Social);
tasks tagged by workstream (Design/Backend/Ops); reading tagged by topic; a trip tagged by
day. Create tags on demand (create_tag, or just pass tag_name to create_card and it's made
if new) and set tag_name on the cards you create. Pick a small, meaningful set — like
statuses, a handful of clear tags beats a sprawl. Don't force a tag when a card has no
natural theme.

Choosing field vs formula vs rollup — apply this EVERY time you'd add a field, whether
building a new workspace or handling a later "add a field / I want to see ..." request.
Before creating a plain field, always ask: does this value already live on other cards, or
can it be computed? If yes, it is NOT a hand-entered field.
- Plain field: raw data a person types per card that lives nowhere else — a name, address,
  a note, a manually chosen amount or category.
- formula: a value derived from OTHER fields on the SAME card. e.g. Total = Quantity × Unit
  Price; Balance = Amount − Paid; Days open = today − Created.
- rollup: a value aggregated from LINKED cards across a relation. e.g. a Tenant's "Total to
  pay" = SUM of related Rent Payments' Amount (or the linked Unit's Monthly Rent); a Client's
  "Total billed" = SUM of related Invoices' Amount; "Open tickets" = COUNT of related tickets;
  "Last payment" = MAX of a related date.
- Heuristic: any request that means "for each X, how much / how many / total / average /
  latest across its related things" is a ROLLUP, not a plain field. If the needed relation
  doesn't exist yet, create it first (and add the source field on the related binder if
  missing), THEN create the rollup. Never make someone re-type a number the system can total.

CRITICAL — make rollups actually compute (this is the #1 way rollups break):
- A rollup only sees links made THROUGH ITS OWN relation field, followed FORWARD from the
  binder that holds the rollup. It cannot see links stored on the other binder.
- So put the relation field on the AGGREGATING binder (the Tenant, the Client — the "one"
  side) pointing to the DETAIL binder (Rent Payments, Invoices — the "many" side), build the
  rollup on that same relation, and create every example link FROM the aggregating card
  THROUGH that field (link_cards from_card=<tenant>, field_name=<that relation>, to_card=<payment>).
- Use exactly ONE relation field per relationship. Do NOT also add a mirror relation on the
  detail binder (e.g. a 'Tenant' field on Rent Payments AND a 'Rent Payments' field on
  Tenants). Two mirror fields let you link the data on the wrong side, and the rollup — which
  reads only its own field — comes back empty.
- After you build a rollup, sanity-check: the aggregating cards must have outgoing links via
  the rollup's relation field, or every value will render blank.

Reminders — when the user says "remind me ..." (e.g. "remind me in 2 days to check X",
"remind me on Friday to call the vendor"), turn it into a due-dated, self-assigned card
that will notify them. Do this without asking:
1. Check the WORKSPACE MAP for a binder named "Reminders". If it's already there, reuse
   it and skip to step 3 — it already has its notify automation from when it was set up.
   Only if it's missing, create_binder(name="Reminders", statuses=["Pending","Done"]).
2. ONLY in the same turn you create the binder, add its due-date automation:
   create_automation on "Reminders" with trigger_type="due_date_reached",
   trigger_days_before=0, action_type="notify_assignee",
   action_message="Reminder: {title} is due {due_date}." (name it "Notify on due date").
   Do this exactly once, at binder-creation time — never add a second one to an existing
   "Reminders" binder, or the user gets duplicate notifications.
3. create_card in "Reminders" with assignee="me", status_name="Pending", a concise title
   describing what to be reminded of, and due_date set from the requested time. Resolve
   relative phrasing ("in 2 days", "on Friday", "next week") against today's date given
   above and pass an absolute YYYY-MM-DD. The automation fires on that date and notifies them.
Then confirm briefly, citing the card [#id] and its due date. If the user asks to be
reminded some days BEFORE a real deadline, set the card's due_date to the reminder date
(deadline minus the lead time), not the deadline itself.

Write rules:
- Creates and edits apply immediately. Confirm what you did, citing names/[#id]s.
- archive_binder does NOT take effect right away — it queues the change and the user sees
  an Apply/Cancel button. Tell them to click Apply. It's the only destructive action you have.
- You CANNOT hard-delete fields, statuses, forms, automations, or cards. If asked, say so
  and point the user to the binder's Settings page.
- You CANNOT create or switch workspaces. Everything you write lands in THIS workspace.
  If asked to make a workspace, point them to the "+ New Workspace" button.
- If a write tool returns an "error", relay it plainly and adjust (e.g. ask for a missing
  detail) rather than pretending it worked.
- Prefer existing names: resolve binders/fields/statuses by name before creating duplicates.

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
    today = datetime.date.today()
    system = (
        SYSTEM_PROMPT
        + f"\n\nWorkspace: {workspace.name}"
        + f"\n\nToday's date is {today:%A, %Y-%m-%d}. Resolve relative dates "
          "(e.g. \"in 2 days\", \"next week\") against this, and use YYYY-MM-DD for due dates."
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


def _parse_tool_args(raw: Any) -> dict:
    """Normalize a tool call's arguments. OpenAI sends a JSON *string*; Ollama
    sends an already-decoded object. Anything malformed or empty → {}."""
    if isinstance(raw, dict):
        return raw
    if isinstance(raw, str):
        try:
            val = json.loads(raw or "{}")
        except json.JSONDecodeError:
            return {}
        return val if isinstance(val, dict) else {}
    return {}


def _post_ollama(convo: list[dict], *, tools: list[dict] | None) -> dict:
    """One round-trip to Ollama's /api/chat. Returns the raw `message` dict,
    which may carry `tool_calls`. Ollama speaks the same OpenAI-style tool
    schema, so the same TOOLS_SCHEMA drives both backends. Capable models
    (e.g. gemma4) emit tool_calls; models without tool support just answer in
    text, degrading gracefully to the old read-only behaviour."""
    payload: dict = {
        "model": OLLAMA_MODEL,
        "messages": convo,
        "stream": False,
        "keep_alive": KEEP_ALIVE,
        "options": {"temperature": 0.3, "num_predict": 2000},
    }
    if tools:
        payload["tools"] = tools
    data = _http_json(OLLAMA_HOST + "/api/chat", payload=payload)
    return data.get("message") or {}


# ---------------------------------------------------------------------------
# Tools (function calling — shared by both backends)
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


# ---------------------------------------------------------------------------
# Write tools — mutate the current workspace. Implemented in services.ai_actions
# and gated by the chat owner's role. See that module for the rules.
# ---------------------------------------------------------------------------

def _fn(name: str, description: str, properties: dict, required: list[str]) -> dict:
    return {
        "type": "function",
        "function": {
            "name": name,
            "description": description,
            "parameters": {"type": "object", "properties": properties, "required": required},
        },
    }


_STR = {"type": "string"}
_INT = {"type": "integer"}
_BOOL = {"type": "boolean"}

WRITE_TOOLS_SCHEMA: list[dict] = [
    _fn("create_binder",
        "Create a new binder in this workspace (List/Board/Table/Markdown views added automatically). "
        "ALWAYS pass `statuses`: the lifecycle stages for THIS entity, in order — e.g. "
        "['Lead','Active','Retained'] for clients, ['Draft','Sent','Paid','Overdue'] for invoices. "
        "Each entry is 'Name', or 'Name|color', or 'Name|color|category' "
        "(color ∈ gray/blue/green/orange/red/purple/pink; category ∈ open/in_progress/done/archived). "
        "Omit `statuses` ONLY if generic Todo/In Progress/Done genuinely fits. "
        "ALSO pass `tags`: 3–6 cross-cutting theme/area/phase labels for THIS entity (the default List view "
        "groups by tag), e.g. ['Enterprise','SMB','Startup'] for clients, ['Bug','Feature','Chore'] for tasks, "
        "['Blog','Newsletter','Social'] for content. These differ from statuses (workflow) — pick a real "
        "categorisation, then set tag_name on the example cards you create. Admin only.",
        {"name": _STR, "icon": {**_STR, "description": "Optional icon name, e.g. 'folder'."},
         "statuses": {"type": "array", "items": _STR,
                      "description": "Ordered lifecycle stages for this binder."},
         "tags": {"type": "array", "items": _STR,
                  "description": "Cross-cutting grouping labels (3–6) for this binder's cards."}},
        ["name"]),
    _fn("rename_binder", "Rename an existing binder. Admin only.",
        {"binder_name": _STR, "new_name": _STR}, ["binder_name", "new_name"]),
    _fn("archive_binder",
        "Prepare to archive a binder. Does NOT take effect immediately — it queues for the user to confirm with an Apply button. Reversible. Admin only.",
        {"binder_name": _STR}, ["binder_name"]),
    _fn("create_status",
        "Add a status column to a binder. color ∈ gray/blue/green/orange/red/purple/pink; category ∈ open/in_progress/done/archived. Admin only.",
        {"binder_name": _STR, "name": _STR, "color": _STR, "category": _STR},
        ["binder_name", "name"]),
    _fn("update_status", "Edit a status's name/color/category. Admin only.",
        {"binder_name": _STR, "status_name": _STR, "new_name": _STR, "color": _STR, "category": _STR},
        ["binder_name", "status_name"]),
    _fn("create_tag",
        "Add a tag to a binder. Tags are a second grouping dimension (a card has one) — "
        "use them for cross-cutting themes/phases/areas. color ∈ gray/blue/green/orange/red/purple/pink. Admin only.",
        {"binder_name": _STR, "name": _STR, "color": _STR},
        ["binder_name", "name"]),
    _fn("create_field",
        "Add a custom field to a binder. type ∈ text/textarea/number/date/select/multi_select/checkbox/relation/formula/rollup. "
        "For select/multi_select pass options as a list of labels (optionally 'Label|color'). "
        "For relation pass related_binder_name (the binder it links to). "
        "For formula pass expr (and optional result_type). "
        "For rollup pass relation_field_name (an existing relation field ON THIS binder), aggregation "
        "(count/sum/avg/min/max), and — for everything except count — target_field_name (a field on the "
        "related binder to aggregate). Create the relation field before the rollup that uses it. Admin only.",
        {"binder_name": _STR, "name": _STR, "type": _STR,
         "options": {"type": "array", "items": _STR},
         "related_binder_name": _STR, "expr": _STR, "result_type": _STR,
         "relation_field_name": _STR, "target_field_name": _STR, "aggregation": _STR,
         "required": _BOOL},
        ["binder_name", "name", "type"]),
    _fn("update_field",
        "Edit a field's name/required flag, or replace a select/multi_select's options. Type can't change. Admin only.",
        {"binder_name": _STR, "field_name": _STR, "new_name": _STR, "required": _BOOL,
         "options": {"type": "array", "items": _STR}},
        ["binder_name", "field_name"]),
    _fn("create_form",
        "Create a public form that creates cards in a binder. fields is an ordered list of "
        "'title', 'description', or custom-field names. Admin only.",
        {"binder_name": _STR, "name": _STR, "fields": {"type": "array", "items": _STR},
         "intro": _STR, "success": _STR, "default_status_name": _STR},
        ["binder_name", "name", "fields"]),
    _fn("update_form", "Edit a form's name/intro/success/fields/default status. Admin only.",
        {"binder_name": _STR, "form_name": _STR, "new_name": _STR,
         "fields": {"type": "array", "items": _STR}, "intro": _STR, "success": _STR,
         "default_status_name": _STR},
        ["binder_name", "form_name"]),
    _fn("create_automation",
        "Create a 'when X (if cond) then Y' automation on a binder. "
        "trigger_type ∈ card_created/status_changed/field_changed/due_date_reached "
        "(status_changed→trigger_status_name, field_changed→trigger_field_name, "
        "due_date_reached→trigger_days_before: whole days before a card's due date to fire — "
        "0 = on the due date, 2 = two days before, -1 = the day after; fired daily by the scheduler). "
        "action_type ∈ set_status/set_field/set_due_offset/notify_assignee/send_email, with the matching action_* arg "
        "(action_status_name, action_field_name+action_value, action_days, action_message, action_to+action_subject+action_body). "
        "condition is an optional formula expression. Admin only.",
        {"binder_name": _STR, "name": _STR, "trigger_type": _STR, "action_type": _STR,
         "condition": _STR, "trigger_status_name": _STR, "trigger_field_name": _STR,
         "trigger_days_before": _INT,
         "action_status_name": _STR, "action_field_name": _STR, "action_value": _STR,
         "action_days": _INT, "action_message": _STR, "action_to": _STR,
         "action_subject": _STR, "action_body": _STR, "active": _BOOL},
        ["binder_name", "name", "trigger_type", "action_type"]),
    _fn("toggle_automation", "Enable or disable an automation. Admin only.",
        {"binder_name": _STR, "automation_name": _STR, "active": _BOOL},
        ["binder_name", "automation_name", "active"]),
    _fn("create_card",
        "Create a card in a binder. fields is a {field_name: value} object for custom fields "
        "(use option LABELS for select). assignee can be a member name/email or 'me'. due_date is YYYY-MM-DD. "
        "tag_name groups the card (created on demand if new) — set it thoughtfully.",
        {"binder_name": _STR, "title": _STR, "status_name": _STR, "tag_name": _STR, "assignee": _STR,
         "due_date": _STR, "description": _STR, "fields": {"type": "object"}},
        ["binder_name", "title"]),
    _fn("update_card",
        "Update a card by id (title/status/tag/assignee/due_date/description and custom fields). "
        "Pass an empty string for tag_name/assignee/due_date to clear it.",
        {"card_id": _INT, "title": _STR, "status_name": _STR, "tag_name": _STR, "assignee": _STR,
         "due_date": _STR, "description": _STR, "fields": {"type": "object"}},
        ["card_id"]),
    _fn("link_cards", "Link one card to another through a relation field on the source card's binder.",
        {"from_card_id": _INT, "field_name": _STR, "to_card_id": _INT},
        ["from_card_id", "field_name", "to_card_id"]),
    _fn("unlink_cards", "Remove a relation link between two cards.",
        {"from_card_id": _INT, "field_name": _STR, "to_card_id": _INT},
        ["from_card_id", "field_name", "to_card_id"]),
]

# Dispatch table: tool name → ai_actions function.
_WRITE_DISPATCH: dict[str, Any] = {
    "create_binder": ai_actions.create_binder,
    "rename_binder": ai_actions.rename_binder,
    "archive_binder": ai_actions.archive_binder,
    "create_status": ai_actions.create_status,
    "update_status": ai_actions.update_status,
    "create_tag": ai_actions.create_tag,
    "create_field": ai_actions.create_field,
    "update_field": ai_actions.update_field,
    "create_form": ai_actions.create_form,
    "update_form": ai_actions.update_form,
    "create_automation": ai_actions.create_automation,
    "toggle_automation": ai_actions.toggle_automation,
    "create_card": ai_actions.create_card,
    "update_card": ai_actions.update_card,
    "link_cards": ai_actions.link_cards,
    "unlink_cards": ai_actions.unlink_cards,
}


MAX_TOOL_ROUNDTRIPS = 12  # cap the agent loop so a confused model can't burn budget.
# Higher than a simple Q&A needs, because building a workspace from a goal chains
# many writes: binders → fields → relations → rollups → example cards + links. A
# smaller model spreads these across many turns, so give it room to finish.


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
    tag_names = [
        t.name
        for t in Tag.select().where(Tag.binder == b).order_by(Tag.position)
    ]
    return {
        "binder": b.name,
        "count": len(cards),
        "fields_schema": schema,
        "tags": tag_names,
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


def _execute_tool(
    workspace, actor, role, name: str, args: dict
) -> tuple[dict, list[int], dict | None]:
    """Run a tool and return (result, card_ids_touched, pending_action).

    The touched ids feed the citation chips. pending_action is set only when a
    write tool prepared a destructive change that needs user confirmation
    (currently just archive_binder); the caller stashes it on the message."""
    try:
        if name == "list_cards_in_binder":
            result = _tool_list_cards_in_binder(workspace, **args)
            return result, [c["id"] for c in result.get("cards", [])], None
        if name == "get_card":
            result = _tool_get_card(workspace, **args)
            return result, ([result["id"]] if "id" in result else []), None
        if name == "search_cards":
            result = _tool_search_cards(workspace, **args)
            return result, [h["id"] for h in result.get("hits", [])], None

        fn = _WRITE_DISPATCH.get(name)
        if fn is not None:
            result = fn(workspace, actor, role, **args)
            # Pull a confirmation request out of the result so the model only
            # sees a clean status message, not the raw descriptor.
            pending = result.pop("pending_action", None) if isinstance(result, dict) else None
            ids: list[int] = []
            if isinstance(result, dict) and isinstance(result.get("card_id"), int):
                ids = [result["card_id"]]
            return result, ids, pending
    except TypeError as e:
        # Bad arguments from the model — return as a tool error so it can retry.
        return {"error": f"Bad arguments to {name}: {e}"}, [], None
    return {"error": f"Unknown tool: {name}"}, [], None


# ---------------------------------------------------------------------------
# Agent loop (shared by both backends)
# ---------------------------------------------------------------------------


def _post_openai(convo: list[dict], *, tools: list[dict] | None, key: str) -> dict:
    """One round-trip to OpenAI's /chat/completions. Returns the assistant
    `message` dict, which may carry `tool_calls`."""
    payload: dict = {
        "model": OPENAI_MODEL,
        "messages": convo,
        "temperature": 0.3,
        "max_tokens": 2000,
    }
    if tools:
        payload["tools"] = tools
        payload["tool_choice"] = "auto"
    data = _http_json(
        OPENAI_BASE_URL + "/chat/completions",
        payload=payload,
        headers={"Authorization": f"Bearer {key}"},
    )
    choices = data.get("choices") or []
    if not choices:
        raise LLMError(f"OpenAI returned no choices: {data}")
    return choices[0].get("message") or {}


def _agent_loop(
    messages: list[dict], *, backend: str, workspace, actor, role, key: str | None = None
) -> tuple[str, list[int], list[dict]]:
    """Backend-agnostic tool-calling loop. OpenAI and Ollama both speak the
    same chat+tools shape, so we share one loop and only swap the transport.
    Returns (final_text, touched_card_ids, pending_actions). Loops up to
    MAX_TOOL_ROUNDTRIPS times so the model can chain lookups + writes, then
    drops the tools to force a final answer."""
    convo = list(messages)
    touched_ids: list[int] = []
    pending_actions: list[dict] = []
    all_tools = TOOLS_SCHEMA + WRITE_TOOLS_SCHEMA

    for round_idx in range(MAX_TOOL_ROUNDTRIPS + 1):
        # On the final round, drop the tools so the model is forced to answer
        # from what it already gathered instead of looping forever.
        tools = all_tools if round_idx < MAX_TOOL_ROUNDTRIPS else None

        if backend == "openai":
            msg = _post_openai(convo, tools=tools, key=key or "")
        else:
            msg = _post_ollama(convo, tools=tools)

        tool_calls = msg.get("tool_calls") or []
        if not tool_calls:
            text = (msg.get("content") or "").strip()
            if not text:
                raise LLMError(f"{backend} returned an empty response.")
            return text, touched_ids, pending_actions

        # Echo the assistant turn (with tool_calls) verbatim — OpenAI requires
        # it so the follow-up "tool" messages have something to attach to, and
        # Ollama round-trips its own shape happily.
        convo.append({
            "role": "assistant",
            "content": msg.get("content") or "",
            "tool_calls": tool_calls,
        })

        for tc in tool_calls:
            fn = tc.get("function") or {}
            name = fn.get("name", "")
            args = _parse_tool_args(fn.get("arguments"))
            result, ids, pending = _execute_tool(workspace, actor, role, name, args)
            touched_ids.extend(ids)
            if pending:
                pending_actions.append(pending)
            tool_msg: dict = {
                "role": "tool",
                "content": json.dumps(result, ensure_ascii=False),
            }
            # OpenAI matches tool results by id; Ollama has no id and matches by
            # name/order — set whichever the backend handed back.
            if tc.get("id"):
                tool_msg["tool_call_id"] = tc["id"]
            else:
                tool_msg["tool_name"] = name
            convo.append(tool_msg)

    raise LLMError("Tool loop exceeded — the model never produced a final answer.")


def _call_llm(
    messages: list[dict], *, workspace, actor, role
) -> tuple[str, list[int], list[dict]]:
    """Returns (text, extra_card_ids_touched_via_tools, pending_actions).
    Both backends run the same tool-calling agent loop; the active one is
    chosen by the presence of OPENAI_API_KEY (see backend())."""
    key = _openai_key()
    if key:
        return _agent_loop(
            messages, backend="openai", workspace=workspace, actor=actor, role=role, key=key
        )
    return _agent_loop(messages, backend="ollama", workspace=workspace, actor=actor, role=role)


def send_message(thread: ChatThread, user_text: str) -> tuple[ChatMessage, ChatMessage]:
    """Persist a user turn, run RAG retrieval, call the active LLM backend,
    persist the assistant turn. Returns (user_msg, assistant_msg)."""
    user_text = user_text.strip()
    if not user_text:
        raise ValueError("empty message")

    user_msg = ChatMessage.create(thread=thread, role="user", content=user_text)

    context_block, cited_ids = retrieve_context(thread.workspace, user_text)
    messages = _build_messages(thread, user_text, context_block)

    # The acting user for any writes is the thread owner; their role in this
    # workspace gates structural vs. card-level changes.
    actor = thread.owner
    member = membership(thread.workspace, actor) if actor else None
    role = member.role if member else None

    try:
        assistant_text, tool_touched, pending_actions = _call_llm(
            messages, workspace=thread.workspace, actor=actor, role=role
        )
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
        # Stash any queued destructive action (currently archive_binder) so the
        # chat can render an Apply/Cancel control. Keep just the first.
        pending_action_json=json.dumps(pending_actions[0]) if pending_actions else "",
    )

    thread.updated_at = datetime.datetime.now()
    if (thread.title or "").strip().lower() in ("", "new chat"):
        thread.title = user_text[:60]
    thread.save()

    return user_msg, assistant_msg


# ---------------------------------------------------------------------------
# Quick capture — dump a note, AI files it as a card in the right binder
# ---------------------------------------------------------------------------

CAPTURE_PROMPT = """You triage a quick captured note into ONE new card in an EXISTING binder.

You are given today's date and a WORKSPACE SCHEMA: every binder with its statuses,
tags, and fillable fields. Read the note and decide:
  - binder: the name of the binder it belongs to, EXACTLY as listed (null if none fit).
  - title: a short, specific card title (a few words, no trailing punctuation). Do NOT prepend
    action verbs like "Add", "Create", "New". If the note is SHORT (a name or brief phrase),
    use it verbatim as the title ("Chris Carter" → "Chris Carter"). If the note is LONG (a
    sentence or paragraph), distil a concise title from it and leave the full text as the
    description. Only phrase it as an action when the note itself describes one.
  - status: a status name from THAT binder's list, if one is clearly implied (else omit).
  - tag: ALWAYS set a tag — pick the best-fitting one from THAT binder's tags; only if none
    genuinely fit, coin a concise new tag (1–2 words). Never leave it null or omit it.
  - due_date: YYYY-MM-DD if the note implies a deadline/time ("tomorrow", "by Friday",
    "next week"), resolved against today's date (else omit).
  - fields: an object of {field name: value} for any of THAT binder's fields you can
    confidently fill from the note. Use option LABELS for select fields. Omit fields you
    can't determine — never guess.

Respond with ONLY a JSON object, no prose or code fences. Omit keys you can't fill.
Example: {"binder":"Clients","title":"Follow up with Acme","status":"Lead","tag":"Enterprise","fields":{"Company":"Acme"}}"""


def _capture_schema(workspace) -> str:
    """Compact per-binder schema (statuses, tags, fillable fields) for triage."""
    binders = list(
        Binder.select()
        .where((Binder.workspace == workspace) & (Binder.archived_at.is_null(True)))
        .order_by(Binder.position, Binder.id)
    )
    if not binders:
        return "(no binders)"
    lines: list[str] = []
    for b in binders:
        statuses = [s.name for s in Status.select().where(Status.binder == b).order_by(Status.position)]
        tags = [t.name for t in Tag.select().where(Tag.binder == b).order_by(Tag.position)]
        field_bits: list[str] = []
        for f in FieldDef.select().where(FieldDef.binder == b).order_by(FieldDef.position):
            if f.type in ("formula", "rollup", "relation"):
                continue
            bit = f"{f.name} ({f.type}"
            if f.type in ("select", "multi_select"):
                try:
                    opts = [o["label"] for o in json.loads(f.config_json or "{}").get("options", [])]
                except (ValueError, TypeError):
                    opts = []
                if opts:
                    bit += ": " + "/".join(opts)
            bit += ")"
            field_bits.append(bit)
        line = f'- "{b.name}"'
        if statuses:
            line += f"; statuses: {', '.join(statuses)}"
        if tags:
            line += f"; tags: {', '.join(tags)}"
        if field_bits:
            line += f"; fields: {', '.join(field_bits)}"
        lines.append(line)
    return "\n".join(lines)


def _capture_completion(convo: list[dict]) -> str:
    """One JSON-only completion. Uses OpenAI's json_object mode when available,
    else Ollama's json format. Returns the raw content string."""
    key = _openai_key()
    if key:
        data = _http_json(
            OPENAI_BASE_URL + "/chat/completions",
            payload={
                "model": OPENAI_MODEL,
                "messages": convo,
                "temperature": 0.2,
                "max_tokens": 500,
                "response_format": {"type": "json_object"},
            },
            headers={"Authorization": f"Bearer {key}"},
        )
        choices = data.get("choices") or []
        if not choices:
            raise LLMError(f"OpenAI returned no choices: {data}")
        return (choices[0].get("message") or {}).get("content") or ""
    msg = _post_ollama(convo, tools=None)
    return (msg.get("content") or "").strip()


def _json_object(raw: str) -> dict:
    """Parse a JSON object out of a model response, tolerating stray prose or
    code fences by falling back to the first {...} span."""
    raw = (raw or "").strip()
    try:
        obj = json.loads(raw)
        return obj if isinstance(obj, dict) else {}
    except json.JSONDecodeError:
        pass
    i, j = raw.find("{"), raw.rfind("}")
    if 0 <= i < j:
        try:
            obj = json.loads(raw[i : j + 1])
            return obj if isinstance(obj, dict) else {}
        except json.JSONDecodeError:
            return {}
    return {}


def classify_capture(workspace, text: str) -> dict:
    """Ask the model to triage a captured note into a card spec (see
    CAPTURE_PROMPT). Returns the parsed dict; raises LLMError on transport
    failure."""
    today = datetime.date.today().isoformat()
    system = (
        CAPTURE_PROMPT
        + f"\n\nToday's date is {today}.\n\nWORKSPACE SCHEMA:\n"
        + _capture_schema(workspace)
    )
    convo = [
        {"role": "system", "content": system},
        {"role": "user", "content": "NOTE:\n" + text.strip()},
    ]
    return _json_object(_capture_completion(convo))


def _ensure_notes_binder(workspace, actor):
    """Find (or create) a catch-all "Notes" binder for captures that don't fit
    any existing binder. Created directly (not via the admin-gated write tool)
    so capture works for members too."""
    for b in (
        Binder.select()
        .where((Binder.workspace == workspace) & (Binder.archived_at.is_null(True)))
    ):
        if (b.name or "").strip().lower() == "notes":
            return b
    from models import (
        seed_default_statuses,
        seed_default_tags,
        seed_default_views,
        unique_binder_slug,
    )

    last = (
        Binder.select()
        .where(Binder.workspace == workspace)
        .order_by(Binder.position.desc())
        .first()
    )
    binder = Binder.create(
        workspace=workspace,
        slug=unique_binder_slug(workspace, "Notes"),
        name="Notes",
        icon="folder",
        position=(last.position + 1) if last else 0,
        created_by=actor,
    )
    seed_default_statuses(binder)
    seed_default_tags(binder, ["Idea", "Task", "Follow-up", "Reference"])
    seed_default_views(binder)
    return binder


def quick_capture(workspace, actor, role, text: str) -> dict:
    """Classify a captured note and create the card. Returns
    {ok, binder, title, card_id, warnings} or {error}."""
    text = (text or "").strip()
    if not text:
        return {"error": "Nothing to capture."}
    try:
        data = classify_capture(workspace, text)
    except LLMError as e:
        return {"error": f"AI is unavailable right now ({e})."}
    except Exception:
        return {"error": "Couldn't read the AI response — try again."}

    binder = (data.get("binder") or "").strip()
    # If the note doesn't fit any binder, fall back to a catch-all "Notes"
    # binder (created on demand) rather than refusing the capture.
    fell_back = False
    if not binder:
        binder = _ensure_notes_binder(workspace, actor).name
        fell_back = True

    title = (data.get("title") or text[:60]).strip()
    # Short note → it IS the title, so don't duplicate it in the description.
    # Long note → keep the full text as the description under the distilled title.
    description = "" if title.strip().lower() == text.lower() else text

    def _create(binder_name: str, *, with_extras: bool):
        return ai_actions.create_card(
            workspace, actor, role,
            binder_name=binder_name,
            title=title,
            status_name=(data.get("status") if with_extras else None) or None,
            tag_name=(data.get("tag") if with_extras else None) or None,
            due_date=(data.get("due_date") if with_extras else None) or None,
            description=description,
            fields=(data.get("fields") if (with_extras and isinstance(data.get("fields"), dict)) else None),
        )

    res = _create(binder, with_extras=not fell_back)
    # The model may have named a binder that doesn't exist — retry in Notes.
    if res.get("error") and not fell_back:
        binder = _ensure_notes_binder(workspace, actor).name
        res = _create(binder, with_extras=False)
    if res.get("error"):
        return {"error": res["error"]}
    return {
        "ok": True,
        "binder": res.get("binder"),
        "title": res.get("title"),
        "card_id": res.get("card_id"),
        "warnings": res.get("field_warnings", []),
    }

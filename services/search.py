"""SQLite FTS5-backed search.

The search_index virtual table holds one row per card with three text
columns: title, description, comments (concatenated). workspace_id and
card_id are stored UNINDEXED so we can filter/join without expanding
the inverted index.

The table is rebuilt on writes via index_card / delete_card. We don't
trigger off SQL — Peewee never fires DB triggers for FTS5 anyway — and
keep the hook explicit at the call sites.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Iterable

from models import Card, Comment, db


# ---------------------------------------------------------------------------
# Index maintenance
# ---------------------------------------------------------------------------


def _comments_blob(card: Card) -> str:
    bodies = [
        c.body_md
        for c in Comment.select(Comment.body_md).where(Comment.card == card)
    ]
    return "\n".join(bodies)


def index_card(card: Card) -> None:
    """Insert or replace the FTS row for a card."""
    delete_card(card.id)
    db.execute_sql(
        """
        INSERT INTO search_index
            (title, description, comments, workspace_id, binder_id, card_id)
        VALUES (?, ?, ?, ?, ?, ?)
        """,
        (
            card.title or "",
            card.description_md or "",
            _comments_blob(card),
            card.binder.workspace_id,
            card.binder_id,
            card.id,
        ),
    )


def delete_card(card_id: int) -> None:
    db.execute_sql(
        "DELETE FROM search_index WHERE card_id = ?", (card_id,)
    )


def reindex_card_by_id(card_id: int) -> None:
    """Used by routes that don't already have a Card instance in hand."""
    try:
        card = Card.get_by_id(card_id)
    except Card.DoesNotExist:
        delete_card(card_id)
        return
    index_card(card)


# ---------------------------------------------------------------------------
# Query
# ---------------------------------------------------------------------------


@dataclass
class SearchHit:
    card_id: int
    binder_id: int
    title: str
    snippet: str
    rank: float


import re as _re

# Split on anything that isn't a unicode word char — '-' and '.' become word
# breaks, matching how FTS5's porter/unicode61 tokenizes the indexed text.
_TOKEN_RE = _re.compile(r"\w+", _re.UNICODE)


def _build_match(raw: str) -> str:
    """Turn a free-text query into an FTS5 MATCH expression."""
    if not raw:
        return ""
    tokens = _TOKEN_RE.findall(raw)
    if not tokens:
        return ""
    # Prefix-match every token so "phas" finds "phase 9".
    return " ".join(f'"{tok}"*' for tok in tokens)


def search(
    workspace_id: int,
    q: str,
    *,
    binder_id: int | None = None,
    limit: int = 50,
) -> list[SearchHit]:
    match = _build_match(q)
    if not match:
        return []

    sql = """
        SELECT
            card_id, binder_id, title,
            snippet(search_index, 1, '<mark>', '</mark>', '…', 12) AS snip,
            bm25(search_index) AS rk
        FROM search_index
        WHERE search_index MATCH ?
          AND workspace_id = ?
    """
    params: list[Any] = [match, workspace_id]
    if binder_id is not None:
        sql += " AND binder_id = ?"
        params.append(binder_id)
    sql += " ORDER BY rk LIMIT ?"
    params.append(limit)

    cur = db.execute_sql(sql, params)
    return [
        SearchHit(
            card_id=row[0],
            binder_id=row[1],
            title=row[2] or "",
            snippet=row[3] or "",
            rank=float(row[4]),
        )
        for row in cur.fetchall()
    ]

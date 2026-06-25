"""Full-text card search, backend-aware.

The `search_index` holds one row per card (title, description, concatenated
comments) plus workspace_id / binder_id / card_id for filtering. Two physical
shapes back it, chosen at startup (see models.make_database):

  * SQLite  — an FTS5 virtual table; queried with MATCH / bm25 / snippet.
  * Postgres — a regular table with a `tsvector` column + GIN index; queried
    with @@ / ts_rank / ts_headline.

The index is maintained explicitly on writes via index_card / delete_card
(we never rely on DB triggers), so the call sites stay the same on both.
"""

from __future__ import annotations

import re as _re
from dataclasses import dataclass
from typing import Any

from models import Card, Comment, db, is_postgres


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
    """Insert or replace the search row for a card."""
    title = card.title or ""
    description = card.description_md or ""
    comments = _comments_blob(card)
    ws_id = card.binder.workspace_id

    if is_postgres():
        # Upsert; weight title>description>comments for ranking.
        db.execute_sql(
            """
            INSERT INTO search_index
                (card_id, binder_id, workspace_id, title, description, comments, doc)
            VALUES (%s, %s, %s, %s, %s, %s,
                setweight(to_tsvector('english', %s), 'A') ||
                setweight(to_tsvector('english', %s), 'B') ||
                setweight(to_tsvector('english', %s), 'C'))
            ON CONFLICT (card_id) DO UPDATE SET
                binder_id    = EXCLUDED.binder_id,
                workspace_id = EXCLUDED.workspace_id,
                title        = EXCLUDED.title,
                description  = EXCLUDED.description,
                comments     = EXCLUDED.comments,
                doc          = EXCLUDED.doc
            """,
            (
                card.id, card.binder_id, ws_id,
                title, description, comments,
                title, description, comments,
            ),
        )
        return

    delete_card(card.id)
    db.execute_sql(
        """
        INSERT INTO search_index
            (title, description, comments, workspace_id, binder_id, card_id)
        VALUES (?, ?, ?, ?, ?, ?)
        """,
        (title, description, comments, ws_id, card.binder_id, card.id),
    )


def delete_card(card_id: int) -> None:
    ph = "%s" if is_postgres() else "?"
    db.execute_sql(f"DELETE FROM search_index WHERE card_id = {ph}", (card_id,))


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


# Split on anything that isn't a unicode word char — '-' and '.' become word
# breaks, matching how FTS5's porter/unicode61 (and our Postgres tsquery) tokenize.
_TOKEN_RE = _re.compile(r"\w+", _re.UNICODE)


def _tokens(raw: str) -> list[str]:
    return _TOKEN_RE.findall(raw or "")


def _sqlite_match(tokens: list[str]) -> str:
    # Prefix-match every token so "phas" finds "phase 9".
    return " ".join(f'"{tok}"*' for tok in tokens)


def _pg_tsquery(tokens: list[str]) -> str:
    # Prefix-match each token, AND them together: phas:* & nine:*
    return " & ".join(f"{tok}:*" for tok in tokens)


def search(
    workspace_id: int,
    q: str,
    *,
    binder_id: int | None = None,
    limit: int = 50,
) -> list[SearchHit]:
    tokens = _tokens(q)
    if not tokens:
        return []

    if is_postgres():
        sql = """
            SELECT card_id, binder_id, title,
                ts_headline('english', description, query,
                    'StartSel=<mark>,StopSel=</mark>,MaxFragments=1,MaxWords=12,MinWords=1') AS snip,
                ts_rank(doc, query) AS rk
            FROM search_index, to_tsquery('english', %s) query
            WHERE doc @@ query
              AND workspace_id = %s
        """
        params: list[Any] = [_pg_tsquery(tokens), workspace_id]
        if binder_id is not None:
            sql += " AND binder_id = %s"
            params.append(binder_id)
        sql += " ORDER BY rk DESC LIMIT %s"
        params.append(limit)
    else:
        sql = """
            SELECT
                card_id, binder_id, title,
                snippet(search_index, 1, '<mark>', '</mark>', '…', 12) AS snip,
                bm25(search_index) AS rk
            FROM search_index
            WHERE search_index MATCH ?
              AND workspace_id = ?
        """
        params = [_sqlite_match(tokens), workspace_id]
        if binder_id is not None:
            sql += " AND binder_id = ?"
            params.append(binder_id)
        # bm25 is lower=better, so ascending order is best-first.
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

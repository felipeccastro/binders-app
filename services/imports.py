"""Spreadsheet import: parse → infer → preview → commit.

Pipeline:
1. parse_upload(blob, filename) → ParsedSheet[s]:
   header row + rows of strings. CSV detects comma vs semicolon. XLSX
   reads via openpyxl; one ParsedSheet per worksheet.
2. infer_columns(ParsedSheet) → ColumnInference per column:
   guessed type (text|textarea|number|date|select|multi_select|checkbox)
   plus select options if discrete enough.
3. suggest_mapping(columns, existing_fields) → {col_idx: ("title"|"status"|"assignee"|"due_date"|"new"|"<field_key>")}.
4. dry_run(plan) → DryRunReport.
5. commit(plan, workspace, user) → (cards_created, fields_created, statuses_created).
"""

from __future__ import annotations

import csv
import datetime
import io
import json
import re
from dataclasses import dataclass, field
from typing import Any, Iterable

from openpyxl import load_workbook

from models import (
    Binder,
    Card,
    FieldDef,
    FieldValue,
    Status,
    User,
    Workspace,
    seed_default_views,
    unique_binder_slug,
    unique_card_slug,
)
import secrets

from services.activity import record as record_activity
from services.fields import unique_field_key
from services.search import index_card


# ---------------------------------------------------------------------------
# Parse
# ---------------------------------------------------------------------------


@dataclass
class ParsedSheet:
    name: str
    headers: list[str]
    rows: list[list[str]]

    def preview(self, n: int = 20) -> list[list[str]]:
        return self.rows[:n]


def _sniff_csv_delimiter(text: str) -> str:
    sample = text[:4096]
    semis = sample.count(";")
    commas = sample.count(",")
    return ";" if semis > commas else ","


def _csv_to_sheet(blob: bytes, filename: str) -> list[ParsedSheet]:
    text = blob.decode("utf-8-sig", errors="replace")
    delim = _sniff_csv_delimiter(text)
    reader = csv.reader(io.StringIO(text), delimiter=delim)
    rows = [list(r) for r in reader if any((cell or "").strip() for cell in r)]
    if not rows:
        return []
    headers = [(h or "").strip() for h in rows[0]]
    body = [
        [(cell or "").strip() for cell in row] + [""] * (len(headers) - len(row))
        for row in rows[1:]
    ]
    sheet_name = filename.rsplit(".", 1)[0]
    return [ParsedSheet(name=sheet_name, headers=headers, rows=body)]


def _xlsx_to_sheets(blob: bytes) -> list[ParsedSheet]:
    wb = load_workbook(io.BytesIO(blob), data_only=True, read_only=True)
    sheets: list[ParsedSheet] = []
    for ws in wb.worksheets:
        all_rows = []
        for row in ws.iter_rows(values_only=True):
            cells = [_cell_to_str(v) for v in row]
            if any(c.strip() for c in cells):
                all_rows.append(cells)
        if not all_rows:
            continue
        headers = [h.strip() for h in all_rows[0]]
        body = [
            row + [""] * (len(headers) - len(row))
            for row in all_rows[1:]
        ]
        sheets.append(ParsedSheet(name=ws.title, headers=headers, rows=body))
    return sheets


def _cell_to_str(v: Any) -> str:
    if v is None:
        return ""
    if isinstance(v, datetime.datetime):
        return v.date().isoformat() if v.time() == datetime.time() else v.isoformat()
    if isinstance(v, datetime.date):
        return v.isoformat()
    if isinstance(v, float) and v.is_integer():
        return str(int(v))
    return str(v)


def parse_upload(blob: bytes, filename: str) -> list[ParsedSheet]:
    lower = filename.lower()
    if lower.endswith(".csv") or lower.endswith(".tsv") or lower.endswith(".txt"):
        return _csv_to_sheet(blob, filename)
    if lower.endswith(".xlsx") or lower.endswith(".xlsm"):
        return _xlsx_to_sheets(blob)
    raise ValueError(f"Unsupported file format: {filename}")


# ---------------------------------------------------------------------------
# Type inference
# ---------------------------------------------------------------------------


_DATE_PATTERNS = [
    ("%Y-%m-%d", re.compile(r"^\d{4}-\d{2}-\d{2}$")),
    ("%d/%m/%Y", re.compile(r"^\d{2}/\d{2}/\d{4}$")),
    ("%m/%d/%Y", re.compile(r"^\d{2}/\d{2}/\d{4}$")),  # fallback ambiguity
    ("%d-%m-%Y", re.compile(r"^\d{2}-\d{2}-\d{4}$")),
    ("%Y/%m/%d", re.compile(r"^\d{4}/\d{2}/\d{2}$")),
]

_PT_NUMBER_RE = re.compile(r"^-?\d{1,3}(\.\d{3})*(,\d+)?$")
_EN_NUMBER_RE = re.compile(r"^-?\d{1,3}(,\d{3})*(\.\d+)?$|^-?\d+(\.\d+)?$")
_BOOL_TRUE = {"true", "yes", "y", "1", "sim", "x", "✓"}
_BOOL_FALSE = {"false", "no", "n", "0", "não", "nao", ""}


def _looks_like_date(s: str) -> tuple[bool, str | None]:
    s = s.strip()
    if not s:
        return False, None
    for fmt, pat in _DATE_PATTERNS:
        if pat.match(s):
            try:
                datetime.datetime.strptime(s, fmt)
                return True, fmt
            except ValueError:
                continue
    return False, None


def _looks_like_number(s: str) -> tuple[bool, str | None]:
    s = s.strip()
    if not s:
        return False, None
    if _EN_NUMBER_RE.match(s):
        return True, "en"
    if _PT_NUMBER_RE.match(s):
        return True, "pt"
    return False, None


def _looks_like_bool(s: str) -> bool:
    s = s.strip().lower()
    return s in _BOOL_TRUE or s in _BOOL_FALSE


@dataclass
class ColumnInference:
    header: str
    type: str  # text|textarea|number|date|select|multi_select|checkbox
    options: list[str] = field(default_factory=list)
    date_format: str | None = None
    number_locale: str | None = None  # "en" | "pt" | None


def infer_columns(sheet: ParsedSheet, sample: int = 50) -> list[ColumnInference]:
    out: list[ColumnInference] = []
    for col_idx, header in enumerate(sheet.headers):
        values = [
            (row[col_idx] if col_idx < len(row) else "").strip()
            for row in sheet.rows[:sample]
        ]
        non_empty = [v for v in values if v]
        if not non_empty:
            out.append(ColumnInference(header=header, type="text"))
            continue

        # Date?
        date_hits = [(v, _looks_like_date(v)) for v in non_empty]
        if date_hits and all(hit for _, (hit, _) in date_hits):
            fmt = next((f for _, (hit, f) in date_hits if hit and f), None)
            out.append(ColumnInference(
                header=header, type="date", date_format=fmt,
            ))
            continue

        # Number?
        num_hits = [(_looks_like_number(v)) for v in non_empty]
        if all(hit for hit, _ in num_hits):
            loc = num_hits[0][1]
            out.append(ColumnInference(
                header=header, type="number", number_locale=loc,
            ))
            continue

        # Multi-select?  (commas or semicolons inside cells with bounded value-set)
        sep_hits = sum(1 for v in non_empty if "," in v or ";" in v)
        if sep_hits >= max(2, len(non_empty) // 3):
            parts: list[str] = []
            for v in non_empty:
                for sep in (",", ";"):
                    if sep in v:
                        parts.extend(p.strip() for p in v.split(sep) if p.strip())
                        break
                else:
                    parts.append(v)
            uniq = list(dict.fromkeys(parts))
            if 2 <= len(uniq) <= 20:
                out.append(ColumnInference(
                    header=header, type="multi_select", options=uniq,
                ))
                continue

        # Select? Discrete-enough single-value column.
        uniq = list(dict.fromkeys(non_empty))
        ratio = len(uniq) / len(non_empty)
        if 2 <= len(uniq) <= 12 and ratio <= 0.75:
            out.append(ColumnInference(
                header=header, type="select", options=uniq,
            ))
            continue

        # Checkbox? Boolean-ish two-value column.
        if len(uniq) <= 2 and all(_looks_like_bool(v) for v in non_empty):
            out.append(ColumnInference(header=header, type="checkbox"))
            continue

        # Textarea if long average.
        avg_len = sum(len(v) for v in non_empty) / len(non_empty)
        if avg_len > 80:
            out.append(ColumnInference(header=header, type="textarea"))
            continue

        out.append(ColumnInference(header=header, type="text"))
    return out


# ---------------------------------------------------------------------------
# Column → target slot mapping
# ---------------------------------------------------------------------------


# Built-in slots: title, description, status, assignee, due_date. Anything
# else maps to a new or existing custom field.
BUILTIN_SLOTS = ("title", "description", "status", "assignee", "due_date")

_BUILTIN_HEADERS = {
    "title":       {"title", "name", "task", "subject", "card"},
    "description": {"description", "notes", "details", "body", "summary"},
    "status":      {"status", "state", "stage"},
    "assignee":    {"assignee", "owner", "responsible", "assigned to"},
    "due_date":    {"due", "due date", "deadline", "due_date"},
}


def _norm(s: str) -> str:
    return re.sub(r"[\s_-]+", " ", s.strip().lower())


def suggest_mapping(
    columns: list[ColumnInference],
    existing_fields: list[FieldDef],
) -> dict[int, str]:
    """Map column index → target slot.

    Target slot is one of: "title", "status", "assignee", "due_date",
    "skip", "new:<key>", or "field:<id>" for existing fields.
    """
    used_builtins: set[str] = set()
    mapping: dict[int, str] = {}

    # Computed fields (formula/rollup) are never import targets.
    by_name = {
        _norm(f.name): f
        for f in existing_fields
        if f.type not in ("formula", "rollup")
    }

    for idx, col in enumerate(columns):
        h = _norm(col.header)
        matched = False
        for slot, names in _BUILTIN_HEADERS.items():
            if slot in used_builtins:
                continue
            if h in {_norm(n) for n in names}:
                mapping[idx] = slot
                used_builtins.add(slot)
                matched = True
                break
        if matched:
            continue
        existing = by_name.get(h)
        if existing is not None:
            mapping[idx] = f"field:{existing.id}"
            continue
        # New field — propose the inferred type.
        mapping[idx] = "new"
    # The first column with type=text that isn't yet mapped → title.
    if "title" not in used_builtins:
        for idx, col in enumerate(columns):
            if mapping.get(idx) == "new" and col.type in ("text", "textarea"):
                mapping[idx] = "title"
                break
    return mapping


# ---------------------------------------------------------------------------
# Plan / dry-run / commit
# ---------------------------------------------------------------------------


@dataclass
class ImportPlan:
    sheet: ParsedSheet
    columns: list[ColumnInference]
    mapping: dict[int, str]
    target_binder_id: int | None  # None means "create new with this name"
    new_binder_name: str | None
    new_binder_slug: str | None


@dataclass
class DryRunReport:
    rows_to_create: int
    rows_skipped: int
    new_field_count: int
    new_status_names: list[str]
    target_binder_name: str
    will_create_binder: bool


def _value_from_cell(col: ColumnInference, raw: str) -> Any:
    """Convert a raw cell string to the appropriate Python value."""
    raw = (raw or "").strip()
    if not raw:
        return None
    if col.type == "date":
        for fmt, pat in _DATE_PATTERNS:
            if pat.match(raw):
                try:
                    return datetime.datetime.strptime(raw, fmt).date()
                except ValueError:
                    continue
        return None
    if col.type == "number":
        s = raw
        if col.number_locale == "pt":
            s = s.replace(".", "").replace(",", ".")
        else:
            s = s.replace(",", "")
        try:
            return float(s)
        except ValueError:
            return None
    if col.type == "checkbox":
        return raw.strip().lower() in _BOOL_TRUE
    if col.type == "multi_select":
        sep = ";" if ";" in raw else ","
        return [p.strip() for p in raw.split(sep) if p.strip()]
    return raw


def _slugify_option(label: str) -> str:
    s = re.sub(r"[^a-z0-9]+", "_", label.lower()).strip("_")
    return s or "opt"


def _build_dry_run(plan: ImportPlan, binder: Binder | None) -> DryRunReport:
    rows_total = len(plan.sheet.rows)
    rows_skipped = 0
    title_col: int | None = None
    for idx, slot in plan.mapping.items():
        if slot == "title":
            title_col = idx
            break
    if title_col is None:
        rows_skipped = rows_total
    else:
        for row in plan.sheet.rows:
            v = row[title_col] if title_col < len(row) else ""
            if not (v or "").strip():
                rows_skipped += 1
    new_field_count = sum(1 for s in plan.mapping.values() if s == "new")

    # New statuses inferred from a Status column.
    new_status_names: list[str] = []
    if binder is not None:
        existing_status_names = {
            s.name.lower()
            for s in Status.select().where(Status.binder == binder)
        }
    else:
        existing_status_names = set()
    for idx, slot in plan.mapping.items():
        if slot != "status":
            continue
        seen: set[str] = set()
        for row in plan.sheet.rows:
            v = (row[idx] if idx < len(row) else "").strip()
            if not v:
                continue
            key = v.lower()
            if key in existing_status_names or key in seen:
                continue
            seen.add(key)
            new_status_names.append(v)
        break

    will_create_binder = binder is None
    name = (
        plan.new_binder_name
        if will_create_binder
        else (binder.name if binder else "?")
    )
    return DryRunReport(
        rows_to_create=rows_total - rows_skipped,
        rows_skipped=rows_skipped,
        new_field_count=new_field_count,
        new_status_names=new_status_names,
        target_binder_name=name,
        will_create_binder=will_create_binder,
    )


def dry_run(plan: ImportPlan, workspace: Workspace) -> DryRunReport:
    binder: Binder | None = None
    if plan.target_binder_id:
        try:
            binder = Binder.get(
                (Binder.id == plan.target_binder_id)
                & (Binder.workspace == workspace)
            )
        except Binder.DoesNotExist:
            binder = None
    return _build_dry_run(plan, binder)


def commit(
    plan: ImportPlan, workspace: Workspace, user: User
) -> tuple[int, int, int]:
    """Apply the plan. Returns (cards_created, fields_created, statuses_created)."""
    from peewee import DoesNotExist
    from models import db, WorkspaceMember

    statuses_created = 0
    fields_created = 0
    cards_created = 0
    batch_id = "imp_" + secrets.token_hex(6)

    with db.atomic():
        # Resolve or create the target binder.
        if plan.target_binder_id:
            try:
                binder = Binder.get(
                    (Binder.id == plan.target_binder_id)
                    & (Binder.workspace == workspace)
                )
            except DoesNotExist:
                raise
        else:
            slug = plan.new_binder_slug or unique_binder_slug(
                workspace, plan.new_binder_name or "Imported"
            )
            last = (
                Binder.select()
                .where(Binder.workspace == workspace)
                .order_by(Binder.position.desc())
                .first()
            )
            binder = Binder.create(
                workspace=workspace,
                slug=slug,
                name=plan.new_binder_name or "Imported",
                icon="folder",
                position=(last.position + 1) if last else 0,
                created_by=user,
            )
            seed_default_views(binder)

        # Resolve title column.
        title_col: int | None = None
        description_col: int | None = None
        status_col: int | None = None
        assignee_col: int | None = None
        due_col: int | None = None
        new_field_cols: list[tuple[int, FieldDef]] = []
        existing_field_cols: list[tuple[int, FieldDef]] = []

        # Pre-build new FieldDef rows for columns mapped to "new".
        last_field_pos = (
            FieldDef.select()
            .where(FieldDef.binder == binder)
            .order_by(FieldDef.position.desc())
            .first()
        )
        next_field_pos = (last_field_pos.position + 1) if last_field_pos else 0

        for idx, slot in plan.mapping.items():
            col = plan.columns[idx]
            if slot == "title":
                title_col = idx
            elif slot == "description":
                description_col = idx
            elif slot == "status":
                status_col = idx
            elif slot == "assignee":
                assignee_col = idx
            elif slot == "due_date":
                due_col = idx
            elif slot == "skip":
                continue
            elif slot.startswith("field:"):
                fid = int(slot.split(":", 1)[1])
                try:
                    existing_field_cols.append(
                        (idx, FieldDef.get(
                            (FieldDef.id == fid) & (FieldDef.binder == binder)
                        ))
                    )
                except DoesNotExist:
                    pass
            elif slot == "new":
                cfg: dict[str, Any] = {}
                if col.type in ("select", "multi_select"):
                    cfg["options"] = [
                        {
                            "value": _slugify_option(o),
                            "label": o,
                            "color": "gray",
                        }
                        for o in col.options
                    ]
                fdef = FieldDef.create(
                    binder=binder,
                    key=unique_field_key(binder, col.header or "field"),
                    name=col.header or "Field",
                    type=col.type,
                    position=next_field_pos,
                    config_json=json.dumps(cfg),
                )
                next_field_pos += 1
                new_field_cols.append((idx, fdef))
                fields_created += 1

        # Create/look up statuses if there's a Status column.
        status_lookup: dict[str, Status] = {
            s.name.lower(): s
            for s in Status.select().where(Status.binder == binder)
        }
        next_status_pos = max(
            (s.position for s in status_lookup.values()), default=-1
        ) + 1
        if status_col is not None:
            for row in plan.sheet.rows:
                raw = (row[status_col] if status_col < len(row) else "").strip()
                if not raw:
                    continue
                key = raw.lower()
                if key in status_lookup:
                    continue
                s = Status.create(
                    binder=binder, name=raw, color="gray",
                    category="open", position=next_status_pos,
                )
                status_lookup[key] = s
                next_status_pos += 1
                statuses_created += 1

        # Workspace member lookup for assignee resolution.
        users_by_name: dict[str, User] = {}
        users_by_email: dict[str, User] = {}
        if assignee_col is not None:
            members = (
                User.select()
                .join(WorkspaceMember, on=(WorkspaceMember.user == User.id))
                .where(WorkspaceMember.workspace == workspace)
            )
            for u in members:
                users_by_name[u.name.lower()] = u
                users_by_email[u.email.lower()] = u

        # Resolve a default status (first by position) for rows without one.
        default_status = (
            Status.select()
            .where(Status.binder == binder)
            .order_by(Status.position)
            .first()
        )

        # Create cards.
        last_card = (
            Card.select()
            .where(Card.binder == binder)
            .order_by(Card.position.desc())
            .first()
        )
        next_pos = (last_card.position + 1) if last_card else 0

        for row in plan.sheet.rows:
            title = ""
            if title_col is not None and title_col < len(row):
                title = (row[title_col] or "").strip()
            if not title:
                continue

            status = default_status
            if status_col is not None and status_col < len(row):
                raw = (row[status_col] or "").strip().lower()
                if raw in status_lookup:
                    status = status_lookup[raw]
            assignee: User | None = None
            if assignee_col is not None and assignee_col < len(row):
                raw = (row[assignee_col] or "").strip().lower()
                assignee = users_by_email.get(raw) or users_by_name.get(raw)
            due_date: datetime.date | None = None
            if due_col is not None and due_col < len(row):
                due_date = _value_from_cell(plan.columns[due_col], row[due_col])
                if not isinstance(due_date, datetime.date):
                    due_date = None

            description_md = ""
            if description_col is not None and description_col < len(row):
                description_md = (row[description_col] or "").strip()

            card = Card.create(
                binder=binder,
                title=title,
                slug=unique_card_slug(binder, title),
                description_md=description_md,
                status=status,
                assignee=assignee,
                due_date=due_date,
                created_by=user,
                position=next_pos,
            )
            next_pos += 1
            cards_created += 1
            record_activity(card, user, "imported", batch_id=batch_id)
            index_card(card)

            # Field values for both new + existing custom field columns.
            for idx, fdef in new_field_cols + existing_field_cols:
                if fdef.type in ("formula", "rollup"):
                    continue  # computed at render time; never imported
                col = plan.columns[idx]
                raw = row[idx] if idx < len(row) else ""
                value = _value_from_cell(col, raw)
                if value is None or value == [] or value == "":
                    continue
                cols: dict[str, Any] = {}
                if fdef.type == "number":
                    cols["value_num"] = float(value)
                elif fdef.type == "date" and isinstance(value, datetime.date):
                    cols["value_date"] = value
                elif fdef.type == "checkbox":
                    if value:
                        cols["value_bool"] = True
                    else:
                        continue
                elif fdef.type == "multi_select":
                    allowed = {
                        o["value"]
                        for o in json.loads(fdef.config_json or "{}").get("options", [])
                    }
                    values = [
                        _slugify_option(v) if _slugify_option(v) in allowed
                        else v
                        for v in value
                    ]
                    kept = [v for v in values if v in allowed]
                    if not kept:
                        continue
                    cols["value_json"] = json.dumps(kept)
                elif fdef.type == "select":
                    cfg = json.loads(fdef.config_json or "{}")
                    allowed = {o["value"] for o in cfg.get("options", [])}
                    candidate = _slugify_option(str(value))
                    if candidate not in allowed:
                        continue
                    cols["value_text"] = candidate
                else:
                    cols["value_text"] = str(value)
                FieldValue.create(card=card, field=fdef, **cols)

    return cards_created, fields_created, statuses_created

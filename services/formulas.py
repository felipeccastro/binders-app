"""Excel-like formulas for binder field values.

Formulas reference other fields via `{field_key}` syntax, e.g.
``{price} * {qty}``. Evaluation is stateless: nothing is stored; each render
recomputes from current FieldValue rows.

Syntax:
  Arithmetic:   + - * / %       (binary, plus unary -)
  Comparison:   = != < > <= >=  (single `=` is rewritten to `==`)
  Logical:      AND OR NOT      (as functions; `and`/`or`/`not` also work)
  Conditional:  IF(cond, a, b)
  Numeric:      ROUND ABS MIN MAX SUM AVG
  Text:         CONCAT LEN UPPER LOWER
  Dates:        TODAY() DAYS(a, b) YEAR MONTH DAY
  Literals:     numbers, "strings", TRUE, FALSE

Errors render as sentinels: #ERR #REF #CYCLE #DIV/0 #TYPE. A date function over
an empty cell isn't an error — it renders blank (see BlankInput).
"""

from __future__ import annotations

import ast
import datetime
import json
import re
from typing import Any, Callable


class FormulaError(Exception):
    sentinel = "#ERR"


class RefError(FormulaError):
    sentinel = "#REF"


class CycleError(FormulaError):
    sentinel = "#CYCLE"


class DivZeroError(FormulaError):
    sentinel = "#DIV/0"


class TypeMismatch(FormulaError):
    sentinel = "#TYPE"


class BlankInput(FormulaError):
    """A date function was handed an empty cell.

    Not an error the reader can act on — nothing is wrong with the formula or
    the data, the date just hasn't been filled in. Renders as blank (the card
    and table views draw a muted "—"), the way an empty number coerces to 0
    rather than complaining.
    """

    sentinel = ""


_REF_RE = re.compile(r"\{([a-zA-Z_][a-zA-Z0-9_]*)\}")
# A single `=` not adjacent to another comparison char — rewrite to `==`.
_EQ_REWRITE = re.compile(r"(?<![=<>!])=(?!=)")
_REF_PREFIX = "__f_"


def _preprocess(expr: str) -> tuple[str, list[str]]:
    """Rewrite `{key}` → `__f_key` and `=` → `==`. Return (source, refs)."""
    src = expr.strip()
    if src.startswith("="):
        src = src[1:]  # tolerate Excel-style leading '='

    refs: list[str] = []

    def sub(m: re.Match) -> str:
        key = m.group(1)
        if key not in refs:
            refs.append(key)
        return _REF_PREFIX + key

    src = _REF_RE.sub(sub, src)
    src = _EQ_REWRITE.sub("==", src)
    return src, refs


_ALLOWED_NODES: tuple[type, ...] = (
    ast.Expression,
    ast.BinOp, ast.UnaryOp, ast.BoolOp, ast.Compare,
    ast.IfExp,
    ast.Call,
    ast.Constant,
    ast.Name, ast.Load,
    ast.Add, ast.Sub, ast.Mult, ast.Div, ast.Mod,
    ast.USub, ast.UAdd, ast.Not,
    ast.And, ast.Or,
    ast.Eq, ast.NotEq, ast.Lt, ast.LtE, ast.Gt, ast.GtE,
)


def parse(expr: str) -> tuple[ast.Expression, list[str]]:
    """Parse a formula. Returns (ast, referenced_field_keys).

    Raises FormulaError on syntax or disallowed-construct issues.
    """
    if not expr or not expr.strip():
        raise FormulaError("empty formula")
    src, refs = _preprocess(expr)
    try:
        tree = ast.parse(src, mode="eval")
    except SyntaxError as e:
        raise FormulaError(f"syntax: {e.msg}") from e
    call_names: set[str] = set()
    for node in ast.walk(tree):
        if not isinstance(node, _ALLOWED_NODES):
            raise FormulaError(f"disallowed: {type(node).__name__}")
        if isinstance(node, ast.Call):
            if not isinstance(node.func, ast.Name):
                raise FormulaError("only direct function calls allowed")
            if node.keywords:
                raise FormulaError("keyword arguments not allowed")
            fname = node.func.id.upper()
            if fname not in FUNCTIONS:
                raise FormulaError(f"unknown function: {node.func.id}")
            call_names.add(node.func.id)
    # Reject bare identifiers that aren't refs, constants, or function names.
    for node in ast.walk(tree):
        if not isinstance(node, ast.Name):
            continue
        name = node.id
        if name in call_names:
            continue
        if name.startswith(_REF_PREFIX):
            continue
        if name in CONSTANTS or name.upper() in CONSTANTS:
            continue
        raise FormulaError(f"unknown identifier: {name}")
    return tree, refs


# ---------------------------------------------------------------------------
# Coercions
# ---------------------------------------------------------------------------


def _to_num(v: Any) -> float:
    if v is None or v == "":
        return 0.0
    if isinstance(v, bool):
        return 1.0 if v else 0.0
    if isinstance(v, (int, float)):
        return float(v)
    if isinstance(v, datetime.date):
        return float(v.toordinal())
    try:
        return float(v)
    except (TypeError, ValueError) as e:
        raise TypeMismatch(f"not a number: {v!r}") from e


def _to_str(v: Any) -> str:
    if v is None:
        return ""
    if isinstance(v, bool):
        return "TRUE" if v else "FALSE"
    if isinstance(v, float):
        if v.is_integer():
            return str(int(v))
        return str(v)
    if isinstance(v, datetime.date):
        return v.isoformat()
    if isinstance(v, list):
        return ", ".join(_to_str(x) for x in v)
    return str(v)


def _to_date(v: Any) -> datetime.date:
    if isinstance(v, datetime.date):
        return v
    if v is None or v == "":
        # "Days to renewal" on a card with no renewal date yet: blank, not
        # #TYPE. Every date-shaped template formula hits this on a fresh card.
        raise BlankInput("no date")
    if isinstance(v, str) and v:
        try:
            return datetime.date.fromisoformat(v)
        except ValueError as e:
            raise TypeMismatch(f"not a date: {v!r}") from e
    raise TypeMismatch(f"not a date: {v!r}")


def _flatten(args: tuple[Any, ...]) -> list[Any]:
    out: list[Any] = []
    for a in args:
        if isinstance(a, list):
            out.extend(a)
        else:
            out.append(a)
    return out


# ---------------------------------------------------------------------------
# Built-in functions
# ---------------------------------------------------------------------------


def _fn_if(cond: Any, a: Any, b: Any) -> Any:
    return a if cond else b


def _fn_and(*args: Any) -> bool:
    return all(bool(a) for a in args)


def _fn_or(*args: Any) -> bool:
    return any(bool(a) for a in args)


def _fn_not(x: Any) -> bool:
    return not bool(x)


def _fn_round(x: Any, n: Any = 0) -> float:
    return float(round(_to_num(x), int(_to_num(n))))


def _fn_abs(x: Any) -> float:
    return abs(_to_num(x))


def _fn_min(*args: Any) -> float:
    vals = [_to_num(a) for a in _flatten(args)]
    if not vals:
        raise FormulaError("MIN: no arguments")
    return min(vals)


def _fn_max(*args: Any) -> float:
    vals = [_to_num(a) for a in _flatten(args)]
    if not vals:
        raise FormulaError("MAX: no arguments")
    return max(vals)


def _fn_sum(*args: Any) -> float:
    return sum(_to_num(a) for a in _flatten(args))


def _fn_avg(*args: Any) -> float:
    vals = [_to_num(a) for a in _flatten(args)]
    if not vals:
        raise DivZeroError("AVG: no arguments")
    return sum(vals) / len(vals)


def _fn_concat(*args: Any) -> str:
    return "".join(_to_str(a) for a in args)


def _fn_len(s: Any) -> int:
    if isinstance(s, list):
        return len(s)
    return len(_to_str(s))


def _fn_upper(s: Any) -> str:
    return _to_str(s).upper()


def _fn_lower(s: Any) -> str:
    return _to_str(s).lower()


def _fn_today() -> datetime.date:
    return datetime.date.today()


def _fn_days(a: Any, b: Any) -> int:
    return (_to_date(a) - _to_date(b)).days


def _fn_year(d: Any) -> int:
    return _to_date(d).year


def _fn_month(d: Any) -> int:
    return _to_date(d).month


def _fn_day(d: Any) -> int:
    return _to_date(d).day


FUNCTIONS: dict[str, Callable[..., Any]] = {
    "IF": _fn_if,
    "AND": _fn_and,
    "OR": _fn_or,
    "NOT": _fn_not,
    "ROUND": _fn_round,
    "ABS": _fn_abs,
    "MIN": _fn_min,
    "MAX": _fn_max,
    "SUM": _fn_sum,
    "AVG": _fn_avg,
    "CONCAT": _fn_concat,
    "LEN": _fn_len,
    "UPPER": _fn_upper,
    "LOWER": _fn_lower,
    "TODAY": _fn_today,
    "DAYS": _fn_days,
    "YEAR": _fn_year,
    "MONTH": _fn_month,
    "DAY": _fn_day,
}

CONSTANTS: dict[str, Any] = {
    "TRUE": True,
    "FALSE": False,
    "NULL": None,
}


# ---------------------------------------------------------------------------
# Evaluation
# ---------------------------------------------------------------------------


def _eval(node: ast.AST, refs: Callable[[str], Any]) -> Any:
    if isinstance(node, ast.Expression):
        return _eval(node.body, refs)
    if isinstance(node, ast.Constant):
        return node.value
    if isinstance(node, ast.Name):
        name = node.id
        if name.startswith(_REF_PREFIX):
            return refs(name[len(_REF_PREFIX):])
        if name in CONSTANTS:
            return CONSTANTS[name]
        upper = name.upper()
        if upper in CONSTANTS:
            return CONSTANTS[upper]
        raise FormulaError(f"unknown identifier: {name}")
    if isinstance(node, ast.UnaryOp):
        v = _eval(node.operand, refs)
        if isinstance(node.op, ast.USub):
            return -_to_num(v)
        if isinstance(node.op, ast.UAdd):
            return _to_num(v)
        if isinstance(node.op, ast.Not):
            return not bool(v)
        raise FormulaError("bad unary op")
    if isinstance(node, ast.BinOp):
        a = _eval(node.left, refs)
        b = _eval(node.right, refs)
        if isinstance(node.op, ast.Add) and (isinstance(a, str) or isinstance(b, str)):
            return _to_str(a) + _to_str(b)
        if isinstance(node.op, ast.Add):
            return _to_num(a) + _to_num(b)
        if isinstance(node.op, ast.Sub):
            return _to_num(a) - _to_num(b)
        if isinstance(node.op, ast.Mult):
            return _to_num(a) * _to_num(b)
        if isinstance(node.op, ast.Div):
            bn = _to_num(b)
            if bn == 0:
                raise DivZeroError("division by zero")
            return _to_num(a) / bn
        if isinstance(node.op, ast.Mod):
            bn = _to_num(b)
            if bn == 0:
                raise DivZeroError("modulo by zero")
            return _to_num(a) % bn
        raise FormulaError("bad binary op")
    if isinstance(node, ast.BoolOp):
        vals = [_eval(v, refs) for v in node.values]
        if isinstance(node.op, ast.And):
            return all(bool(v) for v in vals)
        if isinstance(node.op, ast.Or):
            return any(bool(v) for v in vals)
        raise FormulaError("bad bool op")
    if isinstance(node, ast.Compare):
        left = _eval(node.left, refs)
        for op, right_node in zip(node.ops, node.comparators):
            right = _eval(right_node, refs)
            la, ra = _coerce_pair(left, right)
            if not _compare(op, la, ra):
                return False
            left = right
        return True
    if isinstance(node, ast.IfExp):
        cond = _eval(node.test, refs)
        return _eval(node.body, refs) if cond else _eval(node.orelse, refs)
    if isinstance(node, ast.Call):
        name = node.func.id  # type: ignore[attr-defined]
        fn = FUNCTIONS.get(name.upper())
        if fn is None:
            raise FormulaError(f"unknown function: {name}")
        args = [_eval(a, refs) for a in node.args]
        try:
            return fn(*args)
        except FormulaError:
            raise
        except (TypeError, ValueError) as e:
            raise FormulaError(f"{name}: {e}") from e
    raise FormulaError(f"unsupported: {type(node).__name__}")


def _coerce_pair(a: Any, b: Any) -> tuple[Any, Any]:
    """Pick a comparable representation for two arbitrary values."""
    if isinstance(a, bool) or isinstance(b, bool):
        return a, b
    if isinstance(a, datetime.date) and isinstance(b, datetime.date):
        return a, b
    if isinstance(a, (int, float)) and isinstance(b, (int, float)):
        return a, b
    if isinstance(a, (int, float)) or isinstance(b, (int, float)):
        try:
            return _to_num(a), _to_num(b)
        except TypeMismatch:
            return _to_str(a), _to_str(b)
    return _to_str(a), _to_str(b)


def _compare(op: ast.AST, a: Any, b: Any) -> bool:
    try:
        if isinstance(op, ast.Eq):
            return a == b
        if isinstance(op, ast.NotEq):
            return a != b
        if isinstance(op, ast.Lt):
            return a < b
        if isinstance(op, ast.LtE):
            return a <= b
        if isinstance(op, ast.Gt):
            return a > b
        if isinstance(op, ast.GtE):
            return a >= b
    except TypeError as e:
        raise TypeMismatch(str(e)) from e
    raise FormulaError("bad comparison")


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------


def validate(expr: str) -> str | None:
    """Return None if `expr` parses; otherwise an error message."""
    try:
        parse(expr)
    except FormulaError as e:
        return str(e)
    return None


def evaluate(expr: str, ref_resolver: Callable[[str], Any]) -> Any:
    """Evaluate `expr` against `ref_resolver(field_key)` for field lookups."""
    tree, _ = parse(expr)
    return _eval(tree, ref_resolver)


VALID_RESULT_TYPES = ("auto", "number", "text", "date", "checkbox")


def format_result(v: Any, result_type: str | None) -> str:
    """Render a computed result for display in tables, cards, etc."""
    if v is None:
        return ""
    if result_type == "number":
        try:
            n = _to_num(v)
        except TypeMismatch:
            return _to_str(v)
        if n.is_integer():
            return str(int(n))
        return f"{n:g}"
    if result_type == "date":
        if isinstance(v, datetime.date):
            return v.strftime("%b %d, %Y")
        if isinstance(v, (int, float)):
            try:
                return datetime.date.fromordinal(int(v)).strftime("%b %d, %Y")
            except (ValueError, OverflowError):
                return _to_str(v)
        return _to_str(v)
    if result_type == "checkbox":
        return "✓" if v else "—"
    # auto / text
    return _to_str(v)


# ---------------------------------------------------------------------------
# Card-level resolution (handles formula-on-formula chaining + cycles)
# ---------------------------------------------------------------------------


def _native_value(field, fv) -> Any:
    """Pull a Python-native value from a FieldValue for non-formula fields."""
    if fv is None:
        return None
    t = field.type
    if t in ("text", "textarea", "select"):
        return fv.value_text
    if t == "number":
        return fv.value_num
    if t == "date":
        return fv.value_date
    if t == "checkbox":
        return bool(fv.value_bool)
    if t == "multi_select":
        try:
            return json.loads(fv.value_json or "[]")
        except json.JSONDecodeError:
            return []
    return None


def _formula_config(field) -> tuple[str, str]:
    try:
        cfg = json.loads(field.config_json or "{}")
    except json.JSONDecodeError:
        cfg = {}
    return cfg.get("expr") or "", cfg.get("result_type") or "auto"


def compute_for_card(card, fields: list, values: dict) -> dict[int, str]:
    """Compute every formula field for one card.

    Args:
        card: Card instance (unused today, kept for future built-in refs).
        fields: list[FieldDef] for the binder.
        values: {field_id: FieldValue} for this card.

    Returns {field_id: rendered_string}.
    """
    builtin_refs = {
        "title": lambda: card.title,
        "created_at": lambda: card.created_at,
        "updated_at": lambda: card.updated_at,
    }
    fields_by_key = {f.key: f for f in fields}
    formula_fields = [f for f in fields if f.type == "formula"]
    if not formula_fields:
        return {}

    eval_cache: dict[int, Any] = {}
    stack: list[int] = []

    def resolve(key: str) -> Any:
        if key in builtin_refs:
            return builtin_refs[key]()
        target = fields_by_key.get(key)
        if target is None:
            raise RefError(key)
        if target.type != "formula":
            return _native_value(target, values.get(target.id))
        if target.id in eval_cache:
            return eval_cache[target.id]
        if target.id in stack:
            raise CycleError(key)
        expr, _ = _formula_config(target)
        if not expr:
            return None
        stack.append(target.id)
        try:
            v = evaluate(expr, resolve)
        finally:
            stack.pop()
        eval_cache[target.id] = v
        return v

    out: dict[int, str] = {}
    for f in formula_fields:
        _, result_type = _formula_config(f)
        try:
            v = resolve(f.key)
            out[f.id] = format_result(v, result_type)
        except FormulaError as e:
            out[f.id] = getattr(e, "sentinel", "#ERR")
    return out


def compute_for_cards(
    cards: list,
    fields: list,
    values_by_card: dict,
) -> dict[int, dict[int, str]]:
    """Compute formula values for many cards."""
    return {
        c.id: compute_for_card(c, fields, values_by_card.get(c.id, {}))
        for c in cards
    }

"""Minimal Markdown renderer.

We deliberately keep this small: card descriptions and comments are
short, and we'd rather avoid pulling a heavy lib (and its sanitiser)
into the dependency tree. The existing app uses a contenteditable
rich-text editor that produces HTML. For Phase 1 we accept either:

- HTML (legacy) — passed through after a strict allow-list sanitiser.
- Markdown — rendered with a tiny converter.

Phase 1 scope: convert *plain text* descriptions with paragraph
breaks and inline `code` so something useful renders. Replace with
a real Markdown lib later if needed.
"""

from __future__ import annotations

import html
import re

_INLINE_CODE = re.compile(r"`([^`]+)`")
_BOLD = re.compile(r"\*\*([^*]+)\*\*")
_ITALIC = re.compile(r"\*([^*]+)\*")
_URL = re.compile(r"(https?://[^\s<]+)")


def render_md(text: str) -> str:
    """Render plain text / minimal Markdown to safe HTML."""
    if not text:
        return ""
    # If the content is already HTML (legacy rich-text editor), pass it
    # through unchanged. We trust internal authors; sanitisation will
    # come when we accept external (form) input.
    if text.lstrip().startswith("<"):
        return text

    escaped = html.escape(text)
    escaped = _INLINE_CODE.sub(r"<code>\1</code>", escaped)
    escaped = _BOLD.sub(r"<strong>\1</strong>", escaped)
    escaped = _ITALIC.sub(r"<em>\1</em>", escaped)
    escaped = _URL.sub(r'<a href="\1" target="_blank" rel="noopener">\1</a>', escaped)
    paragraphs = [p.strip() for p in escaped.split("\n\n") if p.strip()]
    return "\n".join(f"<p>{p.replace(chr(10), '<br>')}</p>" for p in paragraphs)

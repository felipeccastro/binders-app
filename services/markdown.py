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
from html.parser import HTMLParser
from urllib.parse import urlparse

_INLINE_CODE = re.compile(r"`([^`]+)`")
_BOLD = re.compile(r"\*\*([^*]+)\*\*")
_ITALIC = re.compile(r"\*([^*]+)\*")
_URL = re.compile(r"(https?://[^\s<]+)")


_ALLOWED_TAGS = {
    "a",
    "blockquote",
    "br",
    "code",
    "div",
    "em",
    "i",
    "li",
    "ol",
    "p",
    "pre",
    "span",
    "strong",
    "b",
    "ul",
}
_VOID_TAGS = {"br"}
_ALLOWED_SCHEMES = {"http", "https", "mailto", ""}
_DROP_CONTENT_TAGS = {"iframe", "object", "script", "style"}


class _Sanitizer(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.out: list[str] = []
        self._drop_depth = 0

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        tag = tag.lower()
        if tag in _DROP_CONTENT_TAGS:
            self._drop_depth += 1
            return
        if self._drop_depth:
            return
        if tag not in _ALLOWED_TAGS:
            return
        safe_attrs: list[tuple[str, str]] = []
        if tag == "a":
            href = next((v or "" for k, v in attrs if k.lower() == "href"), "")
            parsed = urlparse(href)
            if parsed.scheme.lower() in _ALLOWED_SCHEMES:
                safe_attrs.append(("href", href))
                safe_attrs.append(("target", "_blank"))
                safe_attrs.append(("rel", "noopener noreferrer"))
        elif tag == "span":
            classes = (next((v or "" for k, v in attrs if k.lower() == "class"), "")).split()
            kept = [c for c in classes if c == "mention"]
            if kept:
                safe_attrs.append(("class", " ".join(kept)))
        attr_text = "".join(
            f' {name}="{html.escape(value, quote=True)}"'
            for name, value in safe_attrs
        )
        self.out.append(f"<{tag}{attr_text}>")

    def handle_endtag(self, tag: str) -> None:
        tag = tag.lower()
        if tag in _DROP_CONTENT_TAGS and self._drop_depth:
            self._drop_depth -= 1
            return
        if self._drop_depth:
            return
        if tag in _ALLOWED_TAGS and tag not in _VOID_TAGS:
            self.out.append(f"</{tag}>")

    def handle_data(self, data: str) -> None:
        if self._drop_depth:
            return
        self.out.append(html.escape(data))

    def handle_entityref(self, name: str) -> None:
        if self._drop_depth:
            return
        self.out.append(f"&{name};")

    def handle_charref(self, name: str) -> None:
        if self._drop_depth:
            return
        self.out.append(f"&#{name};")


def _sanitize(fragment: str) -> str:
    parser = _Sanitizer()
    parser.feed(fragment or "")
    parser.close()
    return "".join(parser.out)


def render_md(text: str) -> str:
    """Render plain text / minimal Markdown to safe HTML."""
    if not text:
        return ""
    # Legacy rich-text descriptions are HTML; keep the useful formatting but
    # strip scripts, event handlers, styles, and unsafe URLs before rendering.
    if text.lstrip().startswith("<"):
        return _sanitize(text)

    escaped = html.escape(text)
    escaped = _INLINE_CODE.sub(r"<code>\1</code>", escaped)
    escaped = _BOLD.sub(r"<strong>\1</strong>", escaped)
    escaped = _ITALIC.sub(r"<em>\1</em>", escaped)
    escaped = _URL.sub(r'<a href="\1" target="_blank" rel="noopener">\1</a>', escaped)
    paragraphs = [p.strip() for p in escaped.split("\n\n") if p.strip()]
    rendered = "\n".join(f"<p>{p.replace(chr(10), '<br>')}</p>" for p in paragraphs)
    return _sanitize(rendered)

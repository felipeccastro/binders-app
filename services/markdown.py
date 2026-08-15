"""Minimal Markdown renderer, plus the HTML → Markdown direction.

Card descriptions are written in a contenteditable rich-text field, so what
lands in ``Card.description_md`` is usually HTML (that's also how inline pasted
images get in — as ``<img>``). The Markdown view, on the other hand, is a plain
text document: it must never show tag soup. So this module handles both
directions:

- ``render_md(text)``  — HTML (legacy/editor) or Markdown → safe HTML.
- ``html_to_markdown(text)`` — editor HTML → clean Markdown for the document.

Both are deliberately small: descriptions are short, and we'd rather not pull a
heavy Markdown lib (and its sanitiser) into the dependency tree.

Inline images
-------------
A pasted image is a ``data:`` URI — tens of KB of base64 that would swamp the
Markdown document. ``html_to_markdown`` therefore emits it as a short, stable
token, ``![alt](inline-image-1)``, and ``restore_inline_images`` puts the real
data back when the edited document is applied. So an image the author leaves
alone survives the round-trip; one whose line they delete is deleted.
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
_MD_IMAGE = re.compile(r"!\[([^\]]*)\]\(([^)\s]+)\)")
_MD_LINK = re.compile(r"\[([^\]]+)\]\(([^)\s]+)\)")
_UNRESOLVED_TOKEN_RE = re.compile(r"^inline-image-\d+$")


_ALLOWED_TAGS = {
    "a",
    "blockquote",
    "br",
    "code",
    "div",
    "em",
    "i",
    "img",
    "li",
    "ol",
    "p",
    "pre",
    "span",
    "strong",
    "b",
    "ul",
}
_VOID_TAGS = {"br", "img"}
_ALLOWED_SCHEMES = {"http", "https", "mailto", ""}
_DROP_CONTENT_TAGS = {"iframe", "object", "script", "style"}

# A pasted screenshot arrives inline as base64. Allow it — that's how the
# description field takes images — but cap it, so one paste of a huge PNG can't
# turn a card row into megabytes.
_DATA_IMAGE_RE = re.compile(r"^data:image/(?:png|jpeg|jpg|gif|webp|avif);base64,", re.I)
_MAX_DATA_IMAGE_CHARS = 2_000_000


def _safe_img_src(src: str) -> str | None:
    """An image src we're willing to render: http(s), site-relative, or a
    reasonably sized inline data: image. Anything else (javascript:, an SVG data
    URI, a 5 MB paste) is dropped."""
    src = (src or "").strip()
    if not src:
        return None
    if src.lower().startswith("data:"):
        if not _DATA_IMAGE_RE.match(src) or len(src) > _MAX_DATA_IMAGE_CHARS:
            return None
        return src
    scheme = urlparse(src).scheme.lower()
    if scheme in ("http", "https", ""):
        return src
    return None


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
        elif tag == "img":
            src = _safe_img_src(next((v or "" for k, v in attrs if k.lower() == "src"), ""))
            if src is None:
                return
            safe_attrs.append(("src", src))
            safe_attrs.append(("alt", next((v or "" for k, v in attrs if k.lower() == "alt"), "")))
            safe_attrs.append(("loading", "lazy"))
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


# ---------------------------------------------------------------------------
# Markdown → HTML
# ---------------------------------------------------------------------------

_MD_HEADING = re.compile(r"^\s{0,3}(#{1,6})\s+(.*)$")
_MD_UL = re.compile(r"^(\s*)[-*+]\s+(.*)$")
_MD_OL = re.compile(r"^(\s*)\d+[.)]\s+(.*)$")
_MD_QUOTE = re.compile(r"^\s{0,3}>\s?(.*)$")
_MD_FENCE = re.compile(r"^\s{0,3}```")


def _is_block_start(line: str) -> bool:
    return bool(
        _MD_HEADING.match(line)
        or _MD_UL.match(line)
        or _MD_OL.match(line)
        or _MD_QUOTE.match(line)
        or _MD_FENCE.match(line)
    )


def _inline(text: str) -> str:
    """Inline markup → HTML. Anything that produces a tag with a URL in it is
    parked in a placeholder first, so the later passes (autolink, emphasis)
    can't reach inside an attribute and mangle it."""
    parked: list[str] = []

    def park(fragment: str) -> str:
        parked.append(fragment)
        return f"\x00{len(parked) - 1}\x00"

    s = html.escape(text)
    s = _INLINE_CODE.sub(lambda m: park(f"<code>{m.group(1)}</code>"), s)

    def image(m: re.Match) -> str:
        raw = html.unescape(m.group(2))
        # An unresolved round-trip token (the source description is gone) is
        # not an image — show its alt text rather than a broken one.
        src = None if _UNRESOLVED_TOKEN_RE.match(raw) else _safe_img_src(raw)
        if src is None:
            return park(html.escape(m.group(1)))
        return park(
            f'<img src="{html.escape(src, quote=True)}" '
            f'alt="{html.escape(m.group(1), quote=True)}" loading="lazy">'
        )

    s = _MD_IMAGE.sub(image, s)
    s = _MD_LINK.sub(
        lambda m: park(f'<a href="{m.group(2)}">{m.group(1)}</a>'), s
    )
    s = _URL.sub(lambda m: park(f'<a href="{m.group(1)}">{m.group(1)}</a>'), s)
    s = _BOLD.sub(r"<strong>\1</strong>", s)
    s = _ITALIC.sub(r"<em>\1</em>", s)
    return re.sub(r"\x00(\d+)\x00", lambda m: parked[int(m.group(1))], s)


def _list_block(lines: list[str], i: int, n: int) -> tuple[str, int]:
    """Consume the run of list lines starting at `i` — including deeper-indented
    ones, which become nested lists inside the item above them. Returns the
    HTML and the index of the first line that isn't part of the list."""
    first = _MD_OL.match(lines[i]) or _MD_UL.match(lines[i])
    assert first is not None
    base = len(first.group(1).expandtabs(4))
    ordered = bool(_MD_OL.match(lines[i]))
    items: list[tuple[str, list[str]]] = []

    while i < n:
        ol = _MD_OL.match(lines[i])
        match = ol or _MD_UL.match(lines[i])
        if match is None:
            break
        indent = len(match.group(1).expandtabs(4))
        if indent < base or (indent == base and bool(ol) != ordered):
            break
        if indent > base:
            nested, i = _list_block(lines, i, n)
            if not items:
                items.append(("", []))
            items[-1][1].append(nested)
            continue
        items.append((match.group(2), []))
        i += 1

    tag = "ol" if ordered else "ul"
    body = "".join(f"<li>{_inline(t)}{''.join(kids)}</li>" for t, kids in items)
    return f"<{tag}>{body}</{tag}>", i


def _markdown_to_html(text: str) -> str:
    lines = text.split("\n")
    out: list[str] = []
    i, n = 0, len(lines)
    while i < n:
        line = lines[i]

        if _MD_FENCE.match(line):
            i += 1
            code: list[str] = []
            while i < n and not _MD_FENCE.match(lines[i]):
                code.append(lines[i])
                i += 1
            i += 1  # closing fence (or EOF)
            out.append(f"<pre><code>{html.escape(chr(10).join(code))}</code></pre>")
            continue

        if not line.strip():
            i += 1
            continue

        m = _MD_HEADING.match(line)
        if m:
            # No <h*> in the allow-list: a card description sits inside a modal
            # where a real heading would tower over everything around it.
            out.append(f"<p><strong>{_inline(m.group(2).strip())}</strong></p>")
            i += 1
            continue

        if _MD_UL.match(line) or _MD_OL.match(line):
            block, i = _list_block(lines, i, n)
            out.append(block)
            continue

        if _MD_QUOTE.match(line):
            quoted: list[str] = []
            while i < n and _MD_QUOTE.match(lines[i]):
                quoted.append(_MD_QUOTE.match(lines[i]).group(1))
                i += 1
            out.append(f"<blockquote>{_markdown_to_html(chr(10).join(quoted))}</blockquote>")
            continue

        para: list[str] = []
        while i < n and lines[i].strip() and not _is_block_start(lines[i]):
            para.append(lines[i].strip())
            i += 1
        out.append("<p>" + "<br>".join(_inline(p) for p in para) + "</p>")

    return "\n".join(out)


def render_md(text: str) -> str:
    """Render Markdown (or legacy/editor HTML) to safe HTML."""
    if not text:
        return ""
    # The rich-text editor stores HTML; keep the useful formatting but strip
    # scripts, event handlers, styles, and unsafe URLs before rendering.
    if text.lstrip().startswith("<"):
        return _sanitize(text)
    return _sanitize(_markdown_to_html(text))


# ---------------------------------------------------------------------------
# HTML → Markdown
# ---------------------------------------------------------------------------

_HTML_TAG_RE = re.compile(
    r"</?(?:p|div|br|ul|ol|li|h[1-6]|blockquote|pre|code|strong|em|b|i|a|span|img)\b",
    re.I,
)
_INLINE_IMAGE_TOKEN = "inline-image-{}"
_INLINE_IMAGE_TOKEN_RE = re.compile(r"!\[[^\]]*\]\(inline-image-(\d+)\)")
_HEADING_TAGS = {"h1", "h2", "h3", "h4", "h5", "h6"}


class _ToMarkdown(HTMLParser):
    """Editor HTML → Markdown. Only the constructs the description field can
    actually produce (paragraphs, line breaks, emphasis, lists, quotes, code,
    links, images) — everything else degrades to its text."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self._stack: list[list[str]] = [[]]
        self._lists: list[int | None] = []   # None = bullet, int = ordered counter
        self._links: list[str] = []
        self._pre = 0
        self.data_images: list[str] = []     # inline data: URIs, in document order

    # -- buffer helpers ----------------------------------------------------
    def _write(self, text: str) -> None:
        if text:
            self._stack[-1].append(text)

    def _current(self) -> str:
        return "".join(self._stack[-1])

    def _newlines(self, count: int) -> None:
        """End the current block: make sure the buffer ends with at least
        `count` newlines. A no-op while the buffer is still empty, so a
        document never opens with blank lines."""
        text = self._current().rstrip(" \t")
        if not text:
            self._stack[-1] = []
            return
        have = len(text) - len(text.rstrip("\n"))
        self._stack[-1] = [text + "\n" * max(count - have, 0)]

    # -- parser callbacks --------------------------------------------------
    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        tag = tag.lower()
        attr = {k.lower(): (v or "") for k, v in attrs}
        if tag == "br":
            if self._pre:
                self._write("\n")
            else:
                self._soft_break()
            return
        if self._pre:
            return
        if tag in ("strong", "b"):
            self._write("**")
        elif tag in ("em", "i"):
            self._write("*")
        elif tag == "code":
            self._write("`")
        elif tag == "a":
            href = attr.get("href", "").strip()
            self._links.append(href)
            if href:
                self._write("[")
        elif tag == "img":
            self._write(self._image(attr))
        elif tag in ("ul", "ol"):
            # A nested list continues the item above it — one line break, not
            # the blank line that would split it into a second list.
            self._newlines(1 if self._lists else 2)
            self._lists.append(0 if tag == "ol" else None)
        elif tag == "li":
            self._newlines(1)
            indent = "  " * max(len(self._lists) - 1, 0)
            if self._lists and self._lists[-1] is not None:
                self._lists[-1] += 1
                self._write(f"{indent}{self._lists[-1]}. ")
            else:
                self._write(f"{indent}- ")
        elif tag == "blockquote":
            self._newlines(2)
            self._stack.append([])
        elif tag == "pre":
            self._newlines(2)
            self._stack.append([])
            self._pre += 1
        elif tag in _HEADING_TAGS:
            self._newlines(2)
            # `#` and `##` are the Markdown document's tag and card markers, so
            # a heading inside a description has to start below them.
            self._write("#" * max(int(tag[1]), 3) + " ")
        elif tag in ("p", "div", "section", "article", "tr", "hr"):
            self._newlines(2)

    def handle_startendtag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        self.handle_starttag(tag, attrs)

    def handle_endtag(self, tag: str) -> None:
        tag = tag.lower()
        if tag == "pre" and self._pre:
            self._pre -= 1
            body = "".join(self._stack.pop()).strip("\n")
            self._write(f"```\n{body}\n```")
            self._newlines(2)
            return
        if self._pre:
            return
        if tag in ("strong", "b"):
            self._write("**")
        elif tag in ("em", "i"):
            self._write("*")
        elif tag == "code":
            self._write("`")
        elif tag == "a":
            href = self._links.pop() if self._links else ""
            if href:
                self._write(f"]({href})")
        elif tag in ("ul", "ol"):
            if self._lists:
                self._lists.pop()
            self._newlines(1 if self._lists else 2)
        elif tag == "li":
            self._newlines(1)
        elif tag == "blockquote":
            body = "".join(self._stack.pop()).strip("\n")
            quoted = "\n".join(f"> {ln}".rstrip() for ln in body.split("\n"))
            self._write(quoted)
            self._newlines(2)
        elif tag in _HEADING_TAGS or tag in ("p", "div", "section", "article", "tr"):
            self._newlines(2)

    def handle_data(self, data: str) -> None:
        if self._pre:
            self._write(data)
            return
        # &nbsp; is layout padding in a contenteditable, not content: an empty
        # line the author made with Enter arrives as "<p>&nbsp;</p>".
        text = re.sub(r"\s+", " ", data.replace("\xa0", " "))
        current = self._current()
        at_line_start = not current or current.endswith("\n")
        if not text.strip():
            if not at_line_start and not current.endswith(" "):
                self._write(" ")
            return
        if at_line_start:
            text = text.lstrip()
        self._write(text)

    # -- pieces ------------------------------------------------------------
    def _soft_break(self) -> None:
        """<br> is a line break inside a block — always add one, so a run of
        them keeps the blank lines the author typed."""
        if self._current().strip():
            self._stack[-1] = [self._current().rstrip(" \t") + "\n"]

    def _image(self, attr: dict[str, str]) -> str:
        src = _safe_img_src(attr.get("src", ""))
        alt = attr.get("alt", "").strip()
        if src is None:
            return ""
        if src.lower().startswith("data:"):
            # Keep the base64 out of the document; restore_inline_images()
            # swaps the real thing back in when the edit is applied.
            self.data_images.append(src)
            return f"![{alt}]({_INLINE_IMAGE_TOKEN.format(len(self.data_images))})"
        return f"![{alt}]({src})"

    def result(self) -> str:
        # Unclosed blockquote/pre would otherwise strand their buffers.
        return "".join("".join(buf) for buf in self._stack)


def _tokenize_data_images(markdown: str) -> str:
    """Swap `![alt](data:image/…)` for its short token. Needed for descriptions
    that are already Markdown — a card that has been through the document once
    keeps its image as Markdown, and the base64 must stay out of the next one."""
    count = 0

    def swap(m: re.Match) -> str:
        nonlocal count
        count += 1
        return f"]({_INLINE_IMAGE_TOKEN.format(count)})"

    return re.sub(r"\]\(data:image/[^)\s]+\)", swap, markdown)


def html_to_markdown(text: str) -> str:
    """Editor HTML → Markdown. Text that holds no HTML comes back as it was,
    bar its inline images being tokenised."""
    if not text:
        return ""
    if not _HTML_TAG_RE.search(text):
        return _tokenize_data_images(text.strip())
    parser = _ToMarkdown()
    parser.feed(text)
    parser.close()
    out = parser.result()
    out = re.sub(r"[ \t]+\n", "\n", out)
    out = re.sub(r"\n{3,}", "\n\n", out)
    return out.strip()


def data_image_srcs(text: str) -> list[str]:
    """The inline data: images in a description, in document order — matching
    the numbering html_to_markdown() hands out."""
    if not text:
        return []
    return [
        m.group(1)
        for m in re.finditer(r'(?:src="|\]\()(data:image/[^"\')\s]+)', text)
    ]


def restore_inline_images(markdown: str, original: str) -> str:
    """Swap `![alt](inline-image-N)` tokens back for the real data: URIs taken
    from the description the tokens were generated from. A token the author
    deleted stays deleted; one they left alone survives the round-trip."""
    if not markdown or "inline-image-" not in markdown:
        return markdown
    srcs = data_image_srcs(original)

    def swap(m: re.Match) -> str:
        idx = int(m.group(1)) - 1
        if 0 <= idx < len(srcs):
            return m.group(0).replace(f"inline-image-{m.group(1)}", srcs[idx])
        return m.group(0)

    return _INLINE_IMAGE_TOKEN_RE.sub(swap, markdown)

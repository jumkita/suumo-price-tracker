"""Convert the daily Note markdown into editor HTML. Draft body only."""

from __future__ import annotations

import html
import re
import uuid
from collections.abc import Callable

HEADING_PATTERN = re.compile(r"^(#{1,3})\s+(.*)$")
UNORDERED_ITEM_PATTERN = re.compile(r"^[*+-]\s+(.*)$")
ORDERED_ITEM_PATTERN = re.compile(r"^(\d+)\.\s+(.*)$")
QUOTE_PATTERN = re.compile(r"^>\s?(.*)$")
HR_PATTERN = re.compile(r"^(?:---|\*\*\*|___)\s*$")
LINK_PATTERN = re.compile(r"\[([^\]]+)\]\((https?://[^)\s]+)\)")
BOLD_PATTERN = re.compile(r"\*\*(.+?)\*\*")
ITALIC_PATTERN = re.compile(r"(?<!\*)\*(?!\*)(.+?)(?<!\*)\*(?!\*)")
HTML_TAG_PATTERN = re.compile(r"<[^>]+>")
NOTE_BLOCK_TAGS = ("p", "h2", "h3", "blockquote")
SAFE_URL_PREFIXES = ("https://", "http://")

UuidFactory = Callable[[], str]


def new_note_uuid() -> str:
    return str(uuid.uuid4())


def strip_duplicate_title_heading(markdown: str, title: str) -> str:
    """Drop the leading H1 when Note already stores the title separately."""
    lines = (markdown or "").splitlines()
    index = 0
    while index < len(lines) and not lines[index].strip():
        index += 1
    if index >= len(lines):
        return markdown or ""
    match = HEADING_PATTERN.match(lines[index].strip())
    if match and match.group(1) == "#" and match.group(2).strip() == (title or "").strip():
        rest = lines[index + 1 :]
        while rest and not rest[0].strip():
            rest = rest[1:]
        return "\n".join(rest).rstrip() + ("\n" if rest else "")
    return markdown or ""


def html_body_length(body_html: str) -> int:
    text = HTML_TAG_PATTERN.sub("", body_html or "")
    return len(html.unescape(text))


def markdown_to_note_html(
    markdown: str,
    *,
    title: str = "",
    uuid_factory: UuidFactory | None = None,
) -> str:
    factory = uuid_factory or new_note_uuid
    source = strip_duplicate_title_heading(markdown, title) if title else (markdown or "")
    blocks = _parse_blocks(source)
    rendered = [_render_block(block, factory) for block in blocks]
    return "".join(part for part in rendered if part)


def markdown_to_dashboard_html(markdown: str, *, title: str = "") -> str:
    """Readable HTML for the public dashboard. Note editor attributes are omitted."""
    source = strip_duplicate_title_heading(markdown, title) if title else (markdown or "")
    blocks = _parse_blocks(source)
    rendered = [_render_dashboard_block(block) for block in blocks]
    return "".join(part for part in rendered if part)


def _parse_blocks(markdown: str) -> list[tuple[str, object]]:
    lines = (markdown or "").splitlines()
    blocks: list[tuple[str, object]] = []
    index = 0
    while index < len(lines):
        raw = lines[index]
        stripped = raw.strip()
        if not stripped:
            index += 1
            continue
        if HR_PATTERN.match(stripped):
            blocks.append(("hr", ""))
            index += 1
            continue
        heading = HEADING_PATTERN.match(stripped)
        if heading:
            level = min(len(heading.group(1)), 3)
            blocks.append(("heading", (level, heading.group(2).strip())))
            index += 1
            continue
        if QUOTE_PATTERN.match(stripped):
            quote_lines: list[str] = []
            while index < len(lines) and QUOTE_PATTERN.match(lines[index].strip()):
                quote_lines.append(QUOTE_PATTERN.match(lines[index].strip()).group(1))
                index += 1
            blocks.append(("quote", quote_lines))
            continue
        unordered = UNORDERED_ITEM_PATTERN.match(stripped)
        if unordered:
            items: list[str] = []
            while index < len(lines) and UNORDERED_ITEM_PATTERN.match(lines[index].strip()):
                items.append(UNORDERED_ITEM_PATTERN.match(lines[index].strip()).group(1))
                index += 1
            blocks.append(("ul", items))
            continue
        ordered = ORDERED_ITEM_PATTERN.match(stripped)
        if ordered:
            items = []
            while index < len(lines) and ORDERED_ITEM_PATTERN.match(lines[index].strip()):
                items.append(ORDERED_ITEM_PATTERN.match(lines[index].strip()).group(2))
                index += 1
            blocks.append(("ol", items))
            continue
        para_lines = [stripped]
        index += 1
        while index < len(lines):
            nxt = lines[index].strip()
            if not nxt or _is_block_start(nxt):
                break
            para_lines.append(nxt)
            index += 1
        blocks.append(("p", para_lines))
    return blocks


def _is_block_start(stripped: str) -> bool:
    return bool(
        HR_PATTERN.match(stripped)
        or HEADING_PATTERN.match(stripped)
        or QUOTE_PATTERN.match(stripped)
        or UNORDERED_ITEM_PATTERN.match(stripped)
        or ORDERED_ITEM_PATTERN.match(stripped)
    )


def _render_block(block: tuple[str, object], uuid_factory: UuidFactory) -> str:
    kind, payload = block
    if kind == "hr":
        return _tagged("p", "——", uuid_factory)
    if kind == "heading":
        level, text = payload  # type: ignore[misc]
        tag = "h2" if int(level) <= 2 else "h3"
        if int(level) == 1:
            tag = "h2"
        return _tagged(tag, _inline_html(str(text)), uuid_factory, already_escaped=True)
    if kind == "quote":
        lines = [str(item) for item in payload]  # type: ignore[union-attr]
        inner = "<br>".join(_inline_html(line) for line in lines)
        return _tagged("blockquote", inner, uuid_factory, already_escaped=True)
    if kind == "ul":
        items = "".join(f"<li>{_inline_html(str(item))}</li>" for item in payload)  # type: ignore[union-attr]
        return f"<ul>{items}</ul>"
    if kind == "ol":
        items = "".join(f"<li>{_inline_html(str(item))}</li>" for item in payload)  # type: ignore[union-attr]
        return f"<ol>{items}</ol>"
    lines = [str(item) for item in payload]  # type: ignore[union-attr]
    inner = "<br>".join(_inline_html(line) for line in lines)
    return _tagged("p", inner, uuid_factory, already_escaped=True)


def _render_dashboard_block(block: tuple[str, object]) -> str:
    kind, payload = block
    if kind == "hr":
        return "<hr />"
    if kind == "heading":
        level, text = payload  # type: ignore[misc]
        tag = "h3" if int(level) >= 3 else "h2"
        return f"<{tag}>{_inline_html(str(text))}</{tag}>"
    if kind == "quote":
        lines = [str(item) for item in payload]  # type: ignore[union-attr]
        inner = "<br>".join(_inline_html(line) for line in lines)
        return f"<blockquote>{inner}</blockquote>"
    if kind == "ul":
        items = "".join(
            f"<li>{_inline_html(str(item))}</li>" for item in payload  # type: ignore[union-attr]
        )
        return f"<ul>{items}</ul>"
    if kind == "ol":
        items = "".join(
            f"<li>{_inline_html(str(item))}</li>" for item in payload  # type: ignore[union-attr]
        )
        return f"<ol>{items}</ol>"
    lines = [str(item) for item in payload]  # type: ignore[union-attr]
    inner = "<br>".join(_inline_html(line) for line in lines)
    return f"<p>{inner}</p>"


def _tagged(
    tag: str,
    inner: str,
    uuid_factory: UuidFactory,
    *,
    already_escaped: bool = False,
) -> str:
    content = inner if already_escaped else html.escape(inner)
    if tag not in NOTE_BLOCK_TAGS:
        return f"<{tag}>{content}</{tag}>"
    uid = uuid_factory()
    return f'<{tag} name="{uid}" id="{uid}">{content}</{tag}>'


def _inline_html(text: str) -> str:
    placeholders: list[str] = []

    def stash(fragment: str) -> str:
        placeholders.append(fragment)
        return f"@@NOTEHTML{len(placeholders) - 1}@@"

    def replace_link(match: re.Match[str]) -> str:
        label = html.escape(match.group(1))
        url = match.group(2)
        if not url.startswith(SAFE_URL_PREFIXES):
            return match.group(1)
        safe_url = html.escape(url, quote=True)
        return stash(f'<a href="{safe_url}">{label}</a>')

    working = LINK_PATTERN.sub(replace_link, text or "")
    working = html.escape(working)
    working = BOLD_PATTERN.sub(lambda match: f"<strong>{match.group(1)}</strong>", working)
    working = ITALIC_PATTERN.sub(lambda match: f"<em>{match.group(1)}</em>", working)
    for index, fragment in enumerate(placeholders):
        working = working.replace(html.escape(f"@@NOTEHTML{index}@@"), fragment)
        working = working.replace(f"@@NOTEHTML{index}@@", fragment)
    return working

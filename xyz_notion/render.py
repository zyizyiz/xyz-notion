"""Render WeRead highlights/reviews to Notion-flavored Markdown."""
from __future__ import annotations

import re

_COLOR_BY_STYLE = {1: "red", 2: "purple", 3: "blue", 4: "green", 5: "yellow"}


def _range_start(value) -> int:
    try:
        return int(str(value or "0").split("-")[0] or 0)
    except ValueError:
        return 0


def _emoji(item: dict) -> str:
    if item["kind"] == "review":
        return "✍️"
    style = item["data"].get("style")
    if style == 0:
        return "💡"
    if style == 1:
        return "⭐"
    if style == 2:
        return "〰️"
    return "💡"


def _text(item: dict) -> str:
    data = item["data"]
    if item["kind"] == "review":
        return str(data.get("content") or "")
    return str(data.get("markText") or "")


def _abstract(item: dict) -> str:
    if item["kind"] != "review":
        return ""
    return str(item["data"].get("abstract") or "")


def _color(item: dict, show_color: bool) -> str | None:
    if not show_color:
        return None
    try:
        return _COLOR_BY_STYLE.get(int(item["data"].get("colorStyle")))
    except (TypeError, ValueError):
        return None


def _render_item(item: dict, show_color: bool, block_style: str) -> tuple[str, int]:
    text = _text(item)
    abstract = _abstract(item)
    icon = _emoji(item)
    color = _color(item, show_color)
    if block_style == "callout" or block_style not in (
        "quote",
        "paragraph",
        "bulleted_list_item",
        "numbered_list_item",
    ):
        attr = f' icon="{icon}"'
        if color:
            attr += f' color="{color}"'
        body = text
        if abstract:
            quoted = abstract.replace("\r\n", "\n").replace("\n", "\n> ")
            body += f"\n\n> {quoted}"
        return f"<callout{attr}>\n{body}\n</callout>", 1
    if block_style == "quote":
        body = "\n".join("> " + line for line in text.splitlines()) or "> "
        blocks = 1
    elif block_style == "bulleted_list_item":
        body = "- " + text.replace("\n", "\n  ")
        blocks = 1
    elif block_style == "numbered_list_item":
        body = "1. " + text.replace("\n", "\n   ")
        blocks = 1
    else:
        body = text
        blocks = 1
    if abstract:
        body += "\n\n> " + abstract.replace("\r\n", "\n").replace("\n", "\n> ")
        blocks += 1
    return body, blocks


def render_note_chunks(
    items: list[dict],
    chapter_info: dict,
    existing_content: str = "",
    show_color: bool = True,
    block_style: str = "callout",
    max_blocks: int = 60,
) -> list[str]:
    """Return Markdown chunks (<= max_blocks blocks each) for new notes."""
    if not items:
        return []

    def sort_key(item: dict):
        uid = int(item.get("chapterUid") or 0)
        info = chapter_info.get(uid) or {}
        idx = info.get("chapterIdx")
        if idx is None:
            idx = 999999 if uid == 1000000 else uid
        return (int(idx), _range_start(item["data"].get("range")), 0 if item["kind"] == "bookmark" else 1)

    grouped: dict[int, list[dict]] = {}
    for item in sorted(items, key=sort_key):
        grouped.setdefault(int(item.get("chapterUid") or 0), []).append(item)

    heading_re_cache: dict[str, bool] = {}
    chunks: list[str] = []
    current: list[str] = []
    current_blocks = 0

    def flush():
        nonlocal current, current_blocks
        if current:
            chunks.append("\n\n".join(current))
            current = []
            current_blocks = 0

    for uid, group in grouped.items():
        info = chapter_info.get(uid) or {}
        title = str(info.get("title") or "").strip()
        if title:
            if title not in heading_re_cache:
                pattern = re.compile(r"^\s*#{1,6}\s+" + re.escape(title) + r"\s*$", re.M)
                heading_re_cache[title] = bool(pattern.search(existing_content or ""))
            if not heading_re_cache[title]:
                level = info.get("level")
                try:
                    level = min(max(int(level), 1), 3)
                except (TypeError, ValueError):
                    level = 2
                if current_blocks + 1 > max_blocks:
                    flush()
                current.append("#" * level + " " + title)
                current_blocks += 1
        for item in group:
            md, blocks = _render_item(item, show_color, block_style)
            if current_blocks + blocks > max_blocks:
                flush()
            current.append(md)
            current_blocks += blocks
    flush()
    return chunks

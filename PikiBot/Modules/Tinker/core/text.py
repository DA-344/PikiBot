"""
PikiBot Noncommercial License 1.1.0

(c) Copyright 2026-present, DA-344
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Sequence
from typing import Any

__all__ = ("clean_code", "paginate", "table")

PAGE_CHARS = 1800
PAGE_LINES = 28
CELL_CHARS = 60


def clean_code(text: str) -> str:
    """Return the code inside a Markdown code block, or the text itself if there is none."""
    # Discord sometimes adds invisible characters around code blocks that change the direction.
    text = re.sub("[\u2066-\u206f]", "", text).strip()
    if match := re.fullmatch(r"```(?:[\w+#.-]*\n)?(.*?)```", text, re.S):
        return match[1].strip("\n")
    if match := re.fullmatch(r"(`{1,2})([^`]+)\1", text):
        return match[2].strip()
    return text


def paginate(text: str) -> list[str]:
    """Split a text into pages that fit in a code block. Lines are only cut if they are too long."""
    # Three backticks would close the code block.
    text = text.replace("```", "`\u200b`\u200b`")
    pages: list[str] = []
    lines: list[str] = []
    size = 0
    for line in text.split("\n"):
        for start in range(0, len(line) or 1, PAGE_CHARS):
            part = line[start : start + PAGE_CHARS]
            if lines and (
                size + len(part) + 1 > PAGE_CHARS or len(lines) >= PAGE_LINES
            ):
                pages.append("\n".join(lines))
                lines, size = [], 0
            lines.append(part)
            size += len(part) + 1
    pages.append("\n".join(lines))
    return pages


def _cell(value: Any) -> str:
    text = "NULL" if value is None else str(value)
    text = text.replace("\r", "").replace("\n", "⏎").replace("\t", " ")
    return text if len(text) <= CELL_CHARS else f"{text[: CELL_CHARS - 1]}…"


def table(headers: Sequence[str], rows: Iterable[Sequence[Any]]) -> str:
    """Align rows in columns."""
    cells = [[_cell(value) for value in row] for row in (headers, *rows)]
    widths = [max(map(len, column)) for column in zip(*cells)]
    lines = [
        " │ ".join(value.ljust(width) for value, width in zip(row, widths)).rstrip()
        for row in cells
    ]
    lines.insert(1, "─┼─".join("─" * width for width in widths))
    return "\n".join(lines)

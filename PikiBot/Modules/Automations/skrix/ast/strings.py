from __future__ import annotations

from typing import Final

from attr import dataclass


class StringLiteralError(ValueError):
    def __init__(self, message: str, offset: int) -> None:
        super().__init__(f"{message} (offset {offset} inside the literal)")
        self.message: str = message
        self.offset: int = offset


@dataclass(frozen=True)
class Literal:
    text: str


@dataclass(frozen=True)
class Interpolation:
    source: str
    offset: int


type StringPart = Literal | Interpolation


_ESCAPES: Final[dict[str, str]] = {
    "n": "\n",
    "r": "\r",
    "b": "\b",
    "t": "\t",
    "f": "\f",
    '"': '"',
    "'": "'",
    "\\": "\\",
    "{": "{",
    "}": "}",
}


def _skip_strings(s: str, i: int) -> int:
    q = s[i]
    start = i
    i += 1

    while i < len(s):
        c = s[i]
        if c == "\\":
            i += 2
        elif c == "{":
            i = _skip_interp(s, i)
        elif c == q:
            return i + 1
        elif c == "}":
            raise StringLiteralError(
                "left a '}' in a nested literal string, write \\}", i
            )
        else:
            i += 1
    raise StringLiteralError("nested string not closed", start)


def _skip_interp(s: str, i: int) -> int:
    start = i
    i += 1

    while i < len(s):
        c = s[i]
        if c == "{":
            i = _skip_interp(s, i)
        elif c in "\"'":
            i = _skip_strings(s, i)
        elif c == "}":
            return i + 1
        else:
            i += 1
    raise StringLiteralError("interpolation not closed", start)


def split_string_literal(raw: str) -> list[StringPart]:
    if len(raw) < 2 or raw[0] not in "\"'" or raw[-1] != raw[0]:
        raise StringLiteralError("not a literal string", 0)

    body = raw[1:-1]
    parts: list[StringPart] = []
    buf: list[str] = []
    i: int = 0

    def flush() -> None:
        if buf:
            parts.append(Literal("".join(buf)))
            buf.clear()

    while i < len(body):
        c = body[i]
        if c == "\\":
            if i + 1 >= len(body) or body[i + 1] not in _ESCAPES:
                raise StringLiteralError("invalid escape sequence", i + 1)
            buf.append(_ESCAPES[body[i + 1]])
            i += 2
        elif c == "{":
            end = _skip_interp(body, i)
            flush()
            parts.append(Interpolation(body[i + 1 : end - 1], offset=i + 2))
            i = end
        elif c == "}":
            raise StringLiteralError(
                "left a '}' in a nested literal string, write \\}", i
            )
        else:
            buf.append(c)
            i += 1

    flush()
    return parts

from __future__ import annotations

from collections import deque
from typing import Any

from attr import dataclass


class SkrixIndentationError(Exception):
    def __init__(self, message: str, line: int, column: int) -> None:
        super().__init__(f"{line}:{column}: {message}")
        self.message: str = message
        self.line: int = line
        self.column: int = column


@dataclass(frozen=True)
class TokenTypes:
    EOF: int
    NEWLINE: int
    INDENT: int
    DEDENT: int
    LPAREN: int
    RPAREN: int
    LBRACK: int
    RBRACK: int
    LBRACE: int
    RBRACE: int

    @classmethod
    def from_parser_class(cls, parser_cls: Any) -> TokenTypes:
        return cls(
            EOF=-1,  # antlr4.Token.EOF
            NEWLINE=parser_cls.NEWLINE,
            INDENT=parser_cls.INDENT,
            DEDENT=parser_cls.DEDENT,
            LPAREN=parser_cls.LPAREN,
            RPAREN=parser_cls.RPAREN,
            LBRACK=parser_cls.LBRACK,
            RBRACK=parser_cls.RBRACK,
            LBRACE=parser_cls.LBRACE,
            RBRACE=parser_cls.RBRACE,
        )


class SkrixTokenSource:
    def __init__(self, lexer: Any, types: TokenTypes, tab_size: int = 4) -> None:
        self._lexer: Any = lexer
        self._t: TokenTypes = types
        self._tab_size: int = tab_size
        self._out: deque[Any] = deque()
        self._indents: list[int] = [0]
        self._open: list[Any] = []
        self._pending_nl: Any | None = None
        self._line_has_content: bool = False
        self._first: bool = True
        self._done: bool = False

    def nextToken(self) -> Any:
        while not self._out:
            self._pull()
        return self._out.popleft()

    def __getattr__(self, name: str) -> Any:
        return getattr(self._lexer, name)

    def _pull(self) -> None:
        if self._done:
            self._out.append(self._eof)
            return
        tok = self._lexer.nextToken()
        t = self._t
        if tok.type == t.EOF:
            self._on_eof(tok)
        elif tok.type == t.NEWLINE:
            if not self._open:
                self._pending_nl = tok
        else:
            self._on_real(tok)

    def _on_real(self, tok: Any) -> None:
        t = self._t
        if self._pending_nl is not None:
            nl, self._pending_nl = self._pending_nl, None
            if self._line_has_content:
                self._out.append(nl)  # NEWLINE for the ending line
                self._line_has_content = False
            self._adjust_indent(self._indent_of(nl), nl, tok)
        elif self._first and tok.column != 0:
            raise SkrixIndentationError(
                "unexpected indentation at file start",
                tok.line,
                tok.column,
            )
        self._first = False

        if tok.type in (t.LPAREN, t.LBRACK, t.LBRACE):
            self._open.append(tok)
        elif tok.type in (t.RPAREN, t.RBRACK, t.RBRACE) and self._open:
            self._open.pop()  # parser reports any close

        self._out.append(tok)
        self._line_has_content = True

    def _on_eof(self, eof: Any) -> None:
        if self._open:
            o = self._open[-1]
            raise SkrixIndentationError(
                f"'{o.text}' unclosed",
                o.line,
                o.column,
            )
        if self._line_has_content:
            self._out.append(self._synth(self._t.NEWLINE, "\n", eof))
            self._line_has_content = False
        while len(self._indents) > 1:
            self._indents.pop()
            self._out.append(self._synth(self._t.DEDENT, "", eof))
        self._eof = eof
        self._out.append(eof)
        self._done = True

    def _indent_of(self, nl: Any) -> int:
        text: str = nl.text
        body = text[2:] if text.startswith("\r\n") else text[1:]
        if " " in body and "\t" in body:
            raise SkrixIndentationError(
                "mixing tabs and newlines in indentation",
                nl.line + 1,
                0,
            )

        width = 0
        for ch in body:
            if ch == "\t":
                width += self._tab_size - (width % self._tab_size)
            else:
                width += 1
        return width

    def _adjust_indent(self, cur: int, nl: Any, nxt: Any) -> None:
        t = self._t
        top = self._indents[-1]
        if not self._line_has_content and self._first:
            if cur > 0:
                raise SkrixIndentationError(
                    "unexpected indentation at file start",
                    nxt.line,
                    nxt.column,
                )
            return
        if cur > top:
            self._indents.append(cur)
            self._out.append(self._synth(t.INDENT, "", nxt))
        elif cur < top:
            while self._indents[-1] > cur:
                self._indents.pop()
                self._out.append(self._synth(t.DEDENT, "", nxt))
            if self._indents[-1] != cur:
                raise SkrixIndentationError(
                    "indentation does not match with any exterior block",
                    nxt.line,
                    nxt.column,
                )

    def _synth(self, ttype: int, text: str, template: Any) -> Any:
        tok = template.clone()
        tok.type = ttype
        tok.text = text
        return tok

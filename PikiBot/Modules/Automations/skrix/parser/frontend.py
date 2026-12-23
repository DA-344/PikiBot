from __future__ import annotations

from typing import Any, Literal

from antlr4 import CommonTokenStream, InputStream
from antlr4.error.ErrorListener import ErrorListener
from attr import dataclass, field

from .generated.SkrixLexer import SkrixLexer
from .generated.SkrixParser import SkrixParser
from .indentation import SkrixTokenSource, TokenTypes


@dataclass(frozen=True)
class Diagnostic:
    line: int
    column: int
    message: str
    phase: Literal["lexer", "indentation", "parser"]

    def __str__(self) -> str:
        return f"{self.line}:{self.column}: [{self.phase}] {self.message}"


class _Collector(ErrorListener):
    def __init__(
        self, phase: Literal["lexer", "indentation", "parser"], sink: list[Diagnostic]
    ) -> None:
        super().__init__()
        self._phase: Literal["lexer", "indentation", "parser"] = phase
        self._sink: list[Diagnostic] = sink

    def syntaxError(self, recognizer, offendingSymbol, line, column, msg, e) -> None:
        self._sink.append(
            Diagnostic(
                line,
                column,
                msg,
                self._phase,
            ),
        )


@dataclass
class ParseResult:
    tree: Any
    diagnostics: list[Diagnostic] = field(factory=list)

    @property
    def ok(self) -> bool:
        return not self.diagnostics


def make_parser(
    text: str, diagnostics: list[Diagnostic], *, indentation: bool = True
) -> SkrixParser:
    lexer: SkrixLexer = SkrixLexer(InputStream(text))
    lexer.removeErrorListeners()
    lexer.addErrorListener(_Collector("lexer", diagnostics))
    source: SkrixLexer | SkrixTokenSource = lexer
    if indentation:
        source = SkrixTokenSource(lexer, TokenTypes.from_parser_class(SkrixParser))
    parser = SkrixParser(CommonTokenStream(source))  # ty: ignore[invalid-argument-type]
    parser.removeErrorListeners()
    parser.addErrorListener(_Collector("parser", diagnostics))
    return parser

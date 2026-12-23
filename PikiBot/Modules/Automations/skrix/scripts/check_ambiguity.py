import sys
from pathlib import Path

from antlr4 import CommonTokenStream, InputStream
from antlr4.atn.PredictionMode import PredictionMode
from antlr4.error.DiagnosticErrorListener import DiagnosticErrorListener

from ..parser.generated.SkrixLexer import SkrixLexer
from ..parser.generated.SkrixParser import SkrixParser
from ..parser.indentation import SkrixTokenSource, TokenTypes

sys.path.insert(0, str(Path(__file__).resolve().parents[-2]))

path = sys.argv[1]
rule = sys.argv[2] if len(sys.argv) > 2 else "program"

lexer = SkrixLexer(InputStream(Path(path).read_text()))
src = SkrixTokenSource(lexer, TokenTypes.from_parser_class(SkrixParser))

p = SkrixParser(CommonTokenStream(src))  # ty: ignore[invalid-argument-type]
p.addErrorListener(DiagnosticErrorListener(exactOnly=False))
p._interp.predictionMode = PredictionMode.LL_EXACT_AMBIG_DETECTION

getattr(p, rule)()

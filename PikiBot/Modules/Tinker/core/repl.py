"""
PikiBot Noncommercial License 1.1.0

(c) Copyright 2026-present, DA-344
"""

from __future__ import annotations

import ast
import builtins
import inspect
import itertools
import linecache
import traceback
from collections.abc import Awaitable, Callable
from types import CodeType
from typing import Any

__all__ = ("Repl", "compile_code", "format_error", "inspect_object")

FUNCTION = "__tinker__"
FILENAME = "<tinker "


class _TopLevel(ast.NodeTransformer):
    """Adapts statements that do not work the same way inside an asynchronous generator."""

    def _skip(self, node: ast.AST) -> ast.AST:
        # The code of nested functions and classes is not changed.
        return node

    visit_FunctionDef = visit_AsyncFunctionDef = visit_ClassDef = visit_Lambda = _skip

    def visit_Return(self, node: ast.Return) -> Any:
        if node.value is None:
            return node
        # Generators cannot return a value, so it is produced before leaving.
        result = ast.copy_location(ast.Expr(ast.Yield(node.value)), node)
        return [result, ast.copy_location(ast.Return(), node)]

    def visit_AnnAssign(self, node: ast.AnnAssign) -> Any:
        # Global variables cannot be annotated inside a function.
        if not isinstance(node.target, ast.Name):
            return node
        if node.value is None:
            return ast.copy_location(ast.Pass(), node)
        return ast.copy_location(ast.Assign([node.target], node.value), node)

    def visit_Global(self, node: ast.Global) -> Any:
        # Every variable is global already.
        return ast.copy_location(ast.Pass(), node)


def compile_code(source: str, filename: str) -> CodeType:
    """Compile code that can use ``await``, ``yield`` and ``return`` outside of a function.

    Running the result defines an asynchronous generator that produces the yielded values, the
    returned one, and the one of the last expression. Its variables are global, so functions and
    later runs can use them.
    """
    module = ast.parse(f"async def {FUNCTION}():\n if False: yield", filename)
    function: Any = module.body[0]
    body = _TopLevel().visit(ast.parse(source, filename)).body
    if body and isinstance(last := body[-1], ast.Expr):
        if not isinstance(last.value, ast.Yield):
            last.value = ast.copy_location(ast.Yield(last.value), last.value)
    function.body += body
    ast.fix_missing_locations(module)

    code = compile(module, filename, "exec", dont_inherit=True)
    inner = next(
        const
        for const in code.co_consts
        if isinstance(const, CodeType) and const.co_name == FUNCTION
    )
    names = sorted(
        name for name in {*inner.co_varnames, *inner.co_cellvars} if name.isidentifier()
    )
    if names:
        function.body.insert(0, ast.Global(names))
        ast.fix_missing_locations(module)
        code = compile(module, filename, "exec", dont_inherit=True)
    return code


def format_error(error: BaseException) -> str:
    """Format an exception, without the frames of this module that called the code."""
    if isinstance(error, SyntaxError):
        return "".join(traceback.format_exception_only(error)).strip()
    trace = error.__traceback__
    while trace and not trace.tb_frame.f_code.co_filename.startswith(FILENAME):
        trace = trace.tb_next
    return "".join(
        traceback.format_exception(type(error), error, trace or error.__traceback__)
    ).strip()


class Repl:
    """Runs Python code, optionally keeping its variables between runs."""

    def __init__(self) -> None:
        self.retain: bool = False
        self.last: Any = None
        self._variables: dict[str, Any] = {}
        self._count = itertools.count(1)

    def set_retain(self, retain: bool) -> None:
        """Choose whether variables are kept. The current ones are forgotten."""
        self.retain = retain
        self._variables = {}

    async def run(
        self,
        source: str,
        variables: dict[str, Any],
        handle: Callable[[Any], Awaitable[Any]],
    ) -> None:
        """Run code and pass every value it produces to ``handle``.

        The code receives what ``handle`` returns as the result of its ``yield``.
        """
        filename = f"{FILENAME}{next(self._count)}>"
        # Tracebacks read the lines from here, because the file does not exist.
        lines = [f"{line}\n" for line in source.splitlines()]
        linecache.cache[filename] = (len(source), None, lines, filename)
        code = compile_code(source, filename)

        scope = self._variables if self.retain else {}
        scope |= {"__builtins__": builtins, "__name__": FUNCTION, "_": self.last}
        scope |= variables
        exec(code, scope)
        generator = scope.pop(FUNCTION)()
        sent: Any = None
        try:
            while True:
                try:
                    value = await generator.asend(sent)
                except StopAsyncIteration:
                    return
                if value is not None:
                    self.last = value
                sent = await handle(value)
        finally:
            await generator.aclose()


def _location(value: Any) -> str:
    lines, start = inspect.getsourcelines(value)
    return f"{inspect.getsourcefile(value)}:{start}-{start + len(lines) - 1}"


def _names(value: Any) -> str:
    names = [name for name in dir(value) if not name.startswith("_")]
    return ", ".join(names)


def inspect_object(value: Any) -> str:
    """Describe an object: its type, where it is defined, its attributes and its documentation."""
    cls = value if isinstance(value, type) else type(value)
    facts: dict[str, Callable[[], Any]] = {
        "Type": lambda: f"{type(value).__module__}.{type(value).__qualname__}",
        "ID": lambda: hex(id(value)),
        "Length": lambda: len(value),
        "Bases": lambda: " → ".join(base.__qualname__ for base in cls.__mro__),
        "Subclasses": lambda: ", ".join(
            item.__qualname__ for item in type.__subclasses__(value)[:10]
        ),
        "Signature": lambda: inspect.signature(value) if callable(value) else None,
        "Source": lambda: _location(inspect.unwrap(value)),
        "Attributes": lambda: _names(value),
    }
    lines = [repr(value)[:500], ""]
    for name, fact in facts.items():
        try:
            result = fact()
        except Exception:
            # Most facts only apply to some objects.
            continue
        if result not in (None, ""):
            lines.append(f"{name:<11}{result}")
    if doc := inspect.getdoc(value):
        lines += ["", doc]
    return "\n".join(lines)

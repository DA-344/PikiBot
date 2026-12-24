"""Compile Skrix rules and evaluate them against a plain-data event."""

from __future__ import annotations

import math
import operator
from collections.abc import Container
from dataclasses import dataclass
from datetime import timedelta
from enum import StrEnum
from typing import Any

from .ast.strings import Interpolation, StringLiteralError, split_string_literal
from .parser.frontend import make_parser
from .parser.generated.SkrixParser import SkrixParser
from .parser.generated.SkrixVisitor import SkrixVisitor
from .parser.indentation import SkrixIndentationError

MAX_SOURCE_BYTES = 12_000
MAX_NAME = 50
MAX_SENDS = 3
MAX_NOTIFICATIONS = 3
NOTIFY = "notify"
"""The function that only the automations of modules and plugins have, instead of sending messages."""


class SkrixError(ValueError):
    pass


class Event(StrEnum):
    MESSAGE_CREATE = "message create"
    MESSAGE_UPDATE = "message update"
    MEMBER_JOIN = "member join"
    MEMBER_LEAVE = "member leave"


@dataclass(frozen=True)
class Rule:
    name: str
    description: str
    handlers: dict[str, Any]
    """By event. The ones of modules and plugins are not in :class:`Event`."""
    interpolations: dict[str, Any]


@dataclass(frozen=True)
class Send:
    text: str
    channel_id: int | None

    def destination(self, source_channel_id: int | None) -> int:
        if source_channel_id is not None:
            if self.channel_id not in (None, source_channel_id):
                raise SkrixError("Message triggers can only send to their own channel.")
            return source_channel_id
        if self.channel_id is None:
            raise SkrixError("This event requires a channel ID.")
        return self.channel_id


def _parse(source: str, *, expression: bool = False) -> Any:
    diagnostics = []
    try:
        parser = make_parser(source, diagnostics, indentation=not expression)
        tree = parser.interpolation().expression() if expression else parser.program()
    except SkrixIndentationError as error:
        raise SkrixError(str(error)) from error
    except RecursionError as error:
        raise SkrixError("The expression is nested too deeply.") from error
    if diagnostics:
        raise SkrixError(str(diagnostics[0]))
    return tree


def compile_rule(
    source: str, *, system: bool = False, events: Container[str] = ()
) -> Rule:
    """Compile a rule. The ones of the system cannot send messages, and have ``notify`` instead.

    ``events`` has the names of the events added by modules and plugins.
    """
    if len(source.encode("utf-8")) > MAX_SOURCE_BYTES:
        raise SkrixError(f"The script must fit in {MAX_SOURCE_BYTES} bytes.")
    declarations = _parse(source).declaration()
    if len(declarations) != 1:
        raise SkrixError("Each file must define one automation.")
    declaration = declarations[0].automationDeclaration()
    name = declaration.automationName.getText().lower()
    if len(name) > MAX_NAME:
        raise SkrixError(f"Automation names can have at most {MAX_NAME} characters.")
    description = None
    handlers = {}
    for item in declaration.automationItem():
        if node := item.descriptionDeclaration():
            if description is not None:
                raise SkrixError("An automation can only have one description.")
            parts = _split(node.STRING().getText())
            if any(isinstance(part, Interpolation) for part in parts):
                raise SkrixError("Descriptions must use plain text.")
            description = "".join(part.text for part in parts)
        else:
            for handler in item.triggerDeclaration().eventHandler():
                pattern = (
                    " ".join(
                        word.getText() for word in handler.eventPattern().eventWord()
                    )
                    .lower()
                    .replace("_", " ")
                )
                if pattern in Event:
                    event = Event(pattern)
                elif pattern in events:
                    event = pattern
                else:
                    raise SkrixError(f"Unknown event {pattern!r}.")
                if event in handlers:
                    raise SkrixError(f"Duplicate handler for {pattern!r}.")
                handlers[event] = handler.block()
    if not handlers:
        raise SkrixError("An automation must have at least one event handler.")
    validator = _Validator(system)
    for block in handlers.values():
        validator.validate(block)
    return Rule(name, description or "", handlers, validator.interpolations)


def _split(raw: str):
    try:
        return split_string_literal(raw)
    except StringLiteralError as error:
        raise SkrixError(str(error)) from error


_NUMBER = (int, float)
_TYPES = {
    "string": (str,),
    "number": _NUMBER,
    "int": (int,),
    "float": (float,),
    "bool": (bool,),
    "list": (list,),
    "duration": (timedelta,),
}
_FUNCTIONS = {
    "len": len,
    "str": str,
    "int": int,
    "float": float,
    "bool": bool,
    "list": list,
    "duration": timedelta,
    "lower": str.lower,
    "upper": str.upper,
    "contains": operator.contains,
    "starts_with": str.startswith,
    "ends_with": str.endswith,
}
_CONSTRUCTORS = {
    "string": str,
    **{name: _FUNCTIONS[name] for name in ("int", "float", "bool", "list", "duration")},
}
_COMPARISONS = {
    "==": operator.eq,
    "is": operator.eq,
    "isequalto": operator.eq,
    "!=": operator.ne,
    "isnot": operator.ne,
    "isnotequalto": operator.ne,
    "<": operator.lt,
    "islessthan": operator.lt,
    "<=": operator.le,
    "islessthanorequalto": operator.le,
    ">": operator.gt,
    "isgreaterthan": operator.gt,
    ">=": operator.ge,
    "isgreaterthanorequalto": operator.ge,
}
_ARITHMETIC = {
    "+": operator.add,
    "-": operator.sub,
    "*": operator.mul,
    "/": operator.truediv,
    "%": operator.mod,
    "**": operator.pow,
}
_DURATION_UNITS = {
    "week",
    "day",
    "hour",
    "minute",
    "second",
    "millisecond",
    "microsecond",
}


def _variable_name(node) -> str:
    if isinstance(node, (SkrixParser.PathExprContext, SkrixParser.VariableExprContext)):
        text = node.getText().removeprefix("{").removesuffix("}")
        if "::" not in text:
            return text
    raise SkrixError("Assignment requires a local variable name.")


class _Validator:
    def __init__(self, system: bool) -> None:
        self.system = system
        self.interpolations: dict[str, Any] = {}

    def validate(self, tree) -> None:
        pending = [tree]
        while pending:
            node = pending.pop()
            match node:
                case SkrixParser.LiteralContext() if node.STRING():
                    for part in _split(node.STRING().getText()):
                        if (
                            isinstance(part, Interpolation)
                            and part.source not in self.interpolations
                        ):
                            expression = _parse(part.source, expression=True)
                            self.interpolations[part.source] = expression
                            pending.append(expression)
                case (
                    SkrixParser.SendStatementContext()
                    | SkrixParser.MessageStatementContext()
                ) if self.system:
                    raise SkrixError("System automations cannot send messages.")
                case SkrixParser.CallContext() if (
                    self.system and node.valueExpression().getText() == NOTIFY
                ):
                    arguments = node.argumentList().arguments()
                    if arguments is not None and arguments.positionalArgument():
                        raise SkrixError(f"Name the arguments: {NOTIFY}(name: value).")
                case SkrixParser.CallContext():
                    target = node.valueExpression()
                    if (
                        not isinstance(target, SkrixParser.PathExprContext)
                        or target.getText() not in _FUNCTIONS
                    ):
                        raise SkrixError("Call a built-in Skrix function by name.")
                case SkrixParser.NewExprContext():
                    if node.path().getText() not in _CONSTRUCTORS:
                        raise SkrixError(
                            f"Unknown constructor {node.path().getText()!r}."
                        )
                case SkrixParser.SetStatementContext():
                    _variable_name(node.target)
                case SkrixParser.TypeReferenceContext():
                    if node.getText() not in _TYPES:
                        raise SkrixError(f"Unknown type {node.getText()!r}.")
            if hasattr(node, "getChildren"):
                pending.extend(node.getChildren())


class _StopTrigger(Exception):
    pass


class _Evaluator(SkrixVisitor):
    def __init__(self, rule: Rule, values: dict[str, Any]) -> None:
        self.rule = rule
        self.values = values
        self.locals: dict[str, Any] = {}
        self.types: dict[str, str] = {}
        self.sends: list[Send] = []
        self.notifications: list[dict[str, Any]] = []
        self.remaining = 1_000

    def visit(self, tree):
        self.remaining -= 1
        if self.remaining < 0:
            raise SkrixError("The trigger exceeded its execution limit.")
        return super().visit(tree)

    def visitBlock(self, ctx):
        for statement in ctx.statement():
            self.visit(statement.getChild(0))

    def visitLetStatement(self, ctx):
        name = ctx.identifier().getText()
        if name in self.values:
            raise SkrixError(f"{name!r} is supplied by the event.")
        value = self.visit(ctx.expression())
        if annotation := ctx.typeReference():
            self.types[name] = annotation.getText()
        else:
            self.types.pop(name, None)
        self._assign(name, value)

    def visitSetStatement(self, ctx):
        name = _variable_name(ctx.target)
        if name not in self.locals:
            raise SkrixError(f"Declare {name!r} with let before assigning it.")
        self._assign(name, self.visit(ctx.value))

    def _assign(self, name, value):
        annotation = self.types.get(name)
        if annotation is not None and type(value) not in _TYPES[annotation]:
            raise SkrixError(f"{name!r} requires a {annotation}.")
        self.locals[name] = value

    def _send(self, text, channel_id=None):
        if not isinstance(text, str) or not text.strip() or len(text) > 2_000:
            raise SkrixError("A message must contain between 1 and 2000 characters.")
        if channel_id is not None and (
            type(channel_id) is not int or not 0 < channel_id < 2**64
        ):
            raise SkrixError("Expected a Discord channel ID.")
        if len(self.sends) >= MAX_SENDS:
            raise SkrixError(f"A trigger can send at most {MAX_SENDS} messages.")
        self.sends.append(Send(text, channel_id))

    def _notify(self, **data):
        if len(self.notifications) >= MAX_NOTIFICATIONS:
            raise SkrixError(f"A trigger can notify at most {MAX_NOTIFICATIONS} times.")
        self.notifications.append(data)

    def visitMessageStatement(self, ctx):
        self._send(self.visit(ctx.content))

    def visitSendStatement(self, ctx):
        recipient = self.visit(ctx.recipient)
        if isinstance(recipient, dict):
            recipient = recipient["id"]
        if isinstance(recipient, str) and recipient.isascii() and recipient.isdecimal():
            recipient = int(recipient)
        if recipient is None:
            raise SkrixError("Send requires an explicit channel.")
        self._send(self.visit(ctx.content), recipient)

    def visitStopStatement(self, ctx):
        raise _StopTrigger

    def visitExpressionStatement(self, ctx):
        self.visit(ctx.expression())

    def visitIfStatement(self, ctx):
        for branch in (ctx, *ctx.elseIfClause()):
            if self.visit(branch.expression()):
                self.visit(branch.block())
                return
        if other := ctx.elseClause():
            self.visit(other.block())

    def visitForStatement(self, ctx):
        values = self.visit(ctx.expression())
        if not isinstance(values, list):
            raise SkrixError("A for loop needs a list.")
        name = ctx.identifier().getText()
        if name in self.values or name in self.types:
            raise SkrixError(f"Use a new name for the loop variable {name!r}.")
        for value in values:
            self.locals[name] = value
            self.visit(ctx.block())

    def visitExpression(self, ctx):
        return self.visit(ctx.orExpression())

    def visitOrExpression(self, ctx):
        operands = ctx.andExpression()
        return (
            self.visit(operands[0])
            if len(operands) == 1
            else any(map(self.visit, operands))
        )

    def visitAndExpression(self, ctx):
        operands = ctx.notExpression()
        return (
            self.visit(operands[0])
            if len(operands) == 1
            else all(map(self.visit, operands))
        )

    def visitNotExpr(self, ctx):
        return not self.visit(ctx.notExpression())

    def visitNotPass(self, ctx):
        return self.visit(ctx.comparison())

    def visitComparison(self, ctx):
        left = self.visit(ctx.left)
        if ctx.right is None:
            return left
        return _COMPARISONS[ctx.comparisonOperator().getText()](
            left, self.visit(ctx.right)
        )

    def _lookup(self, path):
        name, *parts = path.split("::")
        if name in self.locals:
            value = self.locals[name]
        elif name in self.values:
            value = self.values[name]
        else:
            raise SkrixError(f"Unknown variable {name!r}.")
        for part in parts:
            value = self._property(value, part)
        return value

    @staticmethod
    def _property(value, name):
        if not isinstance(value, dict) or name not in value:
            raise SkrixError(f"Unknown property {name!r}.")
        return value[name]

    def visitPathExpr(self, ctx):
        return self._lookup(ctx.path().getText())

    def visitVariableExpr(self, ctx):
        return self._lookup(ctx.variableReference().path().getText())

    def visitOfExpr(self, ctx):
        return self._property(
            self.visit(ctx.valueExpression()), ctx.identifier().getText()
        )

    def visitMemberAccess(self, ctx):
        return self._property(
            self.visit(ctx.valueExpression()), ctx.anyName().getText()
        )

    def visitParenthesized(self, ctx):
        return self.visit(ctx.expression())

    def visitIndex(self, ctx):
        value = self.visit(ctx.valueExpression())
        if not isinstance(value, (str, list, dict)):
            raise SkrixError("Only strings, lists and event records can be indexed.")
        return value[self.visit(ctx.expression())]

    def visitListExpr(self, ctx):
        values = ctx.listLiteral().expression()
        if len(values) > 100:
            raise SkrixError("A list can have at most 100 items.")
        return _bounded([self.visit(value) for value in values])

    def visitLiteralExpr(self, ctx):
        literal = ctx.literal()
        if value := literal.STRING():
            return _bounded(
                "".join(
                    str(self.visit(self.rule.interpolations[part.source]))
                    if isinstance(part, Interpolation)
                    else part.text
                    for part in _split(value.getText())
                )
            )
        if value := literal.NUMBER():
            text = value.getText()
            return _bounded(float(text) if "." in text else int(text))
        return {"true": True, "false": False, "null": None}[literal.getText()]

    def visitDurationExpr(self, ctx):
        duration = ctx.duration()
        units: dict[str, float] = {}
        for number, unit in zip(duration.NUMBER(), duration.IDENTIFIER(), strict=True):
            key = unit.getText().lower().removesuffix("s")
            if key not in _DURATION_UNITS:
                raise SkrixError(f"Unknown duration unit {key!r}.")
            units[key + "s"] = units.get(key + "s", 0) + float(number.getText())
        return timedelta(**units)

    def visitUnary(self, ctx):
        value = self.visit(ctx.valueExpression())
        if type(value) not in _NUMBER:
            raise SkrixError("Unary arithmetic requires a number.")
        return -value if ctx.op.text == "-" else value

    def _arithmetic(self, ctx, kind):
        left, right = map(self.visit, ctx.valueExpression())
        if (
            kind == "+"
            and type(left) is type(right)
            and isinstance(left, (str, list, timedelta))
        ):
            return _bounded(left + right)
        if kind == "-" and isinstance(left, timedelta) and isinstance(right, timedelta):
            return left - right
        if type(left) not in _NUMBER or type(right) not in _NUMBER:
            raise SkrixError(f"{kind} requires numeric operands.")
        if kind == "**" and abs(right) > 64:
            raise SkrixError("The exponent must be between -64 and 64.")
        return _bounded(_ARITHMETIC[kind](left, right))

    def visitAdditive(self, ctx):
        return self._arithmetic(ctx, ctx.op.text)

    def visitMultiplicative(self, ctx):
        return self._arithmetic(ctx, ctx.op.text)

    def visitPower(self, ctx):
        return self._arithmetic(ctx, "**")

    def _call(self, func, argument_list):
        if (arguments := argument_list.arguments()) is None:
            return _bounded(func())
        args = [self.visit(arg.expression()) for arg in arguments.positionalArgument()]
        kwargs = {}
        for arg in arguments.keywordArgument():
            key = arg.anyName().getText()
            if key in kwargs:
                raise SkrixError(f"Duplicate argument {key!r}.")
            kwargs[key] = self.visit(arg.expression())
        return _bounded(func(*args, **kwargs))

    def visitCall(self, ctx):
        name = ctx.valueExpression().getText()
        # The validator only accepts it in the automations of the system.
        function = self._notify if name == NOTIFY else _FUNCTIONS[name]
        return self._call(function, ctx.argumentList())

    def visitNewExpr(self, ctx):
        return self._call(_CONSTRUCTORS[ctx.path().getText()], ctx.argumentList())


def _bounded(value):
    if (
        (isinstance(value, str) and len(value) > MAX_SOURCE_BYTES)
        or (isinstance(value, list) and len(value) > 100)
        or (type(value) is int and value.bit_length() > 128)
        or (isinstance(value, float) and not math.isfinite(value))
        or isinstance(value, complex)
    ):
        raise SkrixError("The expression produced a value outside the supported range.")
    if isinstance(value, list):
        pending = list(value)
        remaining = MAX_SOURCE_BYTES
        while pending:
            child = pending.pop()
            remaining -= len(child) if isinstance(child, str) else 1
            if remaining < 0:
                raise SkrixError("The list exceeded the value size limit.")
            if isinstance(child, list):
                pending.extend(child)
    return value


def run_rule(rule: Rule, event: str, values: dict[str, Any]) -> list[Send]:
    return _run(rule, event, values).sends


def run_system_rule(
    rule: Rule, event: str, values: dict[str, Any]
) -> list[dict[str, Any]]:
    """The arguments of each call to ``notify``."""
    return _run(rule, event, values).notifications


def _run(rule: Rule, event: str, values: dict[str, Any]) -> _Evaluator:
    evaluator = _Evaluator(rule, values)
    block = rule.handlers.get(event)
    if block is None:
        return evaluator
    try:
        evaluator.visit(block)
    except _StopTrigger:
        pass
    except SkrixError:
        raise
    except (
        ArithmeticError,
        ValueError,
        TypeError,
        LookupError,
        RecursionError,
    ) as error:
        raise SkrixError(f"Invalid operation: {error}") from error
    return evaluator

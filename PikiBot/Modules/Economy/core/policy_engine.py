"""
PikiBot Noncommercial License 1.1.0

(c) Copyright 2026-present, DA-344
"""

# Declarative, deterministic policy engine with no access to the database or Discord.
# msgspec validates the format (structure, types, ranges, and unknown fields) in core/schemas.py. This module
# handles semantic validation that depends on scope and evaluation. User-provided code is never executed.
# Monetary amounts are represented in minor currency units.

from __future__ import annotations

from collections.abc import Mapping, Sequence
from decimal import Decimal, InvalidOperation
from typing import Any

import msgspec

from . import schemas as sc
from .enums import (
    BracketMode,
    ChargeBearer,
    ConditionOperator,
    PolicyEffect,
    PolicyScope,
    PolicyValueKind,
)
from .errors import PolicyValidationError
from .i18n import N_, tr, tr_value
from .money import quantize

__all__ = (
    "EFFECTS_BY_SCOPE",
    "SCOPES",
    "AppliedPolicy",
    "Charge",
    "Evaluation",
    "PolicyDef",
    "ScopeSpec",
    "coerce_definition",
    "evaluate",
    "parse_definition",
    "validate_context",
    "validate_definition",
)

MAX_DEPTH = 8
MAX_NODES = 64
MAX_VALUES = 64


class ScopeSpec(msgspec.Struct, frozen=True):
    description: str
    variables: Mapping[str, PolicyValueKind]
    default_base: str | None


_GOOD = {
    "good.key": PolicyValueKind.STRING,
    "good.category": PolicyValueKind.STRING,
    "good.sector": PolicyValueKind.STRING,
}
_TRADE = {
    "amount": PolicyValueKind.NUMBER,
    "quantity": PolicyValueKind.NUMBER,
    "unit_price": PolicyValueKind.NUMBER,
    **_GOOD,
}

SCOPES: dict[PolicyScope, ScopeSpec] = {
    PolicyScope.TRANSACTION: ScopeSpec(
        N_("Domestic market sale"),
        {
            **_TRADE,
            "seller.kind": PolicyValueKind.STRING,
            "seller.company_type": PolicyValueKind.STRING,
            "seller.has_license": PolicyValueKind.BOOL,
            "buyer.kind": PolicyValueKind.STRING,
        },
        "amount",
    ),
    PolicyScope.IMPORT: ScopeSpec(
        N_("Import (buyer country)"),
        {
            **_TRADE,
            "origin.country_id": PolicyValueKind.NUMBER,
            "allocatestion.country_id": PolicyValueKind.NUMBER,
            "buyer.kind": PolicyValueKind.STRING,
        },
        "amount",
    ),
    PolicyScope.EXPORT: ScopeSpec(
        N_("Export (seller country)"),
        {
            **_TRADE,
            "origin.country_id": PolicyValueKind.NUMBER,
            "allocatestion.country_id": PolicyValueKind.NUMBER,
            "seller.company_type": PolicyValueKind.STRING,
            "seller.has_license": PolicyValueKind.BOOL,
        },
        "amount",
    ),
    PolicyScope.COMPANY_PERIOD: ScopeSpec(
        N_("Company period closing"),
        {
            "gross_income": PolicyValueKind.NUMBER,
            "costs": PolicyValueKind.NUMBER,
            "profit": PolicyValueKind.NUMBER,
            "workers": PolicyValueKind.NUMBER,
            "company.sector": PolicyValueKind.STRING,
            "company.type": PolicyValueKind.STRING,
            "company.has_license": PolicyValueKind.BOOL,
        },
        "profit",
    ),
    PolicyScope.LABOR: ScopeSpec(
        N_("Wage payment"),
        {
            "wage": PolicyValueKind.NUMBER,
            "hours_per_cycle": PolicyValueKind.NUMBER,
            "shifts_per_cycle": PolicyValueKind.NUMBER,
            "hourly_wage": PolicyValueKind.NUMBER,
            "company.sector": PolicyValueKind.STRING,
            "company.type": PolicyValueKind.STRING,
        },
        "wage",
    ),
    PolicyScope.ACTIVITY: ScopeSpec(
        N_("Economic activity (production and company creation)"),
        {
            "activity": PolicyValueKind.STRING,
            "company.sector": PolicyValueKind.STRING,
            "company.type": PolicyValueKind.STRING,
            "company.has_license": PolicyValueKind.BOOL,
            "recipe.key": PolicyValueKind.STRING,
            "runs": PolicyValueKind.NUMBER,
        },
        None,
    ),
}

_OPS: dict[PolicyValueKind, frozenset[ConditionOperator]] = {
    PolicyValueKind.NUMBER: frozenset(
        {
            ConditionOperator.EQ,
            ConditionOperator.NE,
            ConditionOperator.GT,
            ConditionOperator.GTE,
            ConditionOperator.LT,
            ConditionOperator.LTE,
            ConditionOperator.IN,
            ConditionOperator.NOT_IN,
        }
    ),
    PolicyValueKind.STRING: frozenset(
        {
            ConditionOperator.EQ,
            ConditionOperator.NE,
            ConditionOperator.IN,
            ConditionOperator.NOT_IN,
        }
    ),
    PolicyValueKind.BOOL: frozenset({ConditionOperator.EQ, ConditionOperator.NE}),
}

_EFFECT_SCOPES: dict[PolicyEffect, frozenset[PolicyScope]] = {
    PolicyEffect.TAX: frozenset(
        {PolicyScope.TRANSACTION, PolicyScope.COMPANY_PERIOD, PolicyScope.LABOR}
    ),
    PolicyEffect.TARIFF: frozenset({PolicyScope.IMPORT, PolicyScope.EXPORT}),
    PolicyEffect.SUBSIDY: frozenset(
        {PolicyScope.TRANSACTION, PolicyScope.COMPANY_PERIOD, PolicyScope.LABOR}
    ),
    PolicyEffect.PROHIBIT: frozenset(SCOPES),
    PolicyEffect.LIMIT: frozenset(SCOPES),
    PolicyEffect.EXEMPT: frozenset(SCOPES),
}


EFFECTS_BY_SCOPE: dict[PolicyScope, tuple[PolicyEffect, ...]] = {
    scope: tuple(effect for effect, scopes in _EFFECT_SCOPES.items() if scope in scopes)
    for scope in PolicyScope
}


# --------------------------------------------------------------------------- result types


class PolicyDef(msgspec.Struct, frozen=True):
    id: int
    name: str
    scope: PolicyScope
    priority: int
    version: int
    definition: sc.PolicyDefinition
    active: bool = True
    valid_from_cycle: int | None = None
    valid_until_cycle: int | None = None

    def __post_init__(self) -> None:
        object.__setattr__(self, "scope", PolicyScope(self.scope))


class Charge(msgspec.Struct, frozen=True):
    policy_id: int
    kind: PolicyEffect
    amount: int
    borne_by: ChargeBearer
    tag: str | None
    label: str


class AppliedPolicy(msgspec.Struct):
    policy_id: int
    version: int
    name: str
    matched: bool
    notes: list[str] = msgspec.field(default_factory=list)


class Evaluation(msgspec.Struct):
    allowed: bool = True
    denials: list[str] = msgspec.field(default_factory=list)
    charges: list[Charge] = msgspec.field(default_factory=list)
    exempted: list[str] = msgspec.field(default_factory=list)
    applied: list[AppliedPolicy] = msgspec.field(default_factory=list)

    def total(
        self, kind: PolicyEffect | str, borne_by: ChargeBearer | str | None = None
    ) -> int:
        effect = PolicyEffect(kind)
        bearer = ChargeBearer(borne_by) if borne_by is not None else None
        return sum(
            c.amount
            for c in self.charges
            if c.kind is effect and (bearer is None or c.borne_by is bearer)
        )

    def explain(self, fmt: Any = str) -> str:
        """Return a readable explanation of the result. ``fmt`` formats monetary amounts."""
        lines: list[str] = []
        for a in self.applied:
            if a.matched:
                lines.append(
                    tr(
                        "• “{name}” (v{version}) applied",
                        name=a.name,
                        version=a.version,
                    )
                    + (": " + "; ".join(a.notes) if a.notes else "")
                )
        for c in self.charges:
            sign = (
                "+"
                if c.kind is PolicyEffect.SUBSIDY
                else "-"
                if c.borne_by is ChargeBearer.PAYEE
                else "+"
            )
            lines.append(
                tr(
                    "  {label} [{kind}] {sign}{amount} (paid by the {payer})",
                    label=c.label,
                    kind=tr_value(c.kind),
                    sign=sign,
                    amount=fmt(c.amount),
                    payer=tr("recipient")
                    if c.borne_by is ChargeBearer.PAYEE
                    else tr("payer"),
                )
            )
        lines += [tr("  Exempt: {tag}", tag=e) for e in self.exempted]
        lines += [f"  ⛔ {d}" for d in self.denials]
        return "\n".join(lines) if lines else tr("No applicable policy.")

    def to_outcome(self, policy_id: int | None = None) -> sc.Outcome:
        return sc.Outcome(
            allowed=self.allowed,
            denials=list(self.denials),
            exempted=list(self.exempted),
            charges=[
                sc.ChargeRecord(c.kind, c.amount, c.borne_by, c.label, c.tag)
                for c in self.charges
                if policy_id is None or c.policy_id == policy_id
            ],
        )


# --------------------------------------------------------------------------- msgspec parsing


def _format_error(exc: Exception) -> str:
    return str(exc)


def parse_definition(raw: str | bytes) -> sc.PolicyDefinition:
    """Decode and validate a policy's JSON structure, types, and ranges using ``msgspec``."""
    try:
        return msgspec.json.decode(raw, type=sc.PolicyDefinition)
    except (msgspec.ValidationError, msgspec.DecodeError) as exc:
        raise PolicyValidationError([_format_error(exc)]) from None


def coerce_definition(obj: Any) -> sc.PolicyDefinition:
    """Like :func:`parse_definition`, but for in-memory structures (templates, wizard, or database)."""
    if isinstance(obj, sc.PolicyDefinition):
        return obj
    try:
        return msgspec.convert(obj, sc.PolicyDefinition)
    except (msgspec.ValidationError, TypeError) as exc:
        raise PolicyValidationError([_format_error(exc)]) from None


# --------------------------------------------------------------------------- semantic validation


def validate_definition(scope: PolicyScope | str, definition: Any) -> list[str]:
    """Return policy errors for a scope (an empty list means valid). This function never raises."""
    try:
        scope = PolicyScope(scope)
    except ValueError:
        return [
            tr(
                "Unknown scope `{scope}`. Valid values: {scopes}",
                scope=scope,
                scopes=", ".join(SCOPES),
            )
        ]
    spec = SCOPES.get(scope)
    if spec is None:
        return [
            tr(
                "Unknown scope `{scope}`. Valid values: {scopes}",
                scope=scope,
                scopes=", ".join(SCOPES),
            )
        ]
    try:
        d = (
            coerce_definition(definition)
            if not isinstance(definition, (str, bytes))
            else parse_definition(definition)
        )
    except PolicyValidationError as exc:
        return exc.errors
    errors: list[str] = []
    if d.when is not None:
        _check_node(d.when, spec, "when", errors, 0, [0])
    for i, effect in enumerate(d.effects):
        _check_effect(effect, scope, spec, f"effects[{i}]", errors)
    return errors


def _num(value: Any) -> Decimal:
    if isinstance(value, bool):
        raise ValueError(tr("it is not a number"))
    if isinstance(value, Decimal):
        number = value
    elif isinstance(value, (int, float)):
        number = Decimal(str(value))
    elif isinstance(value, str):
        number = Decimal(value.strip())
    else:
        raise ValueError(tr("it is not a number"))
    if not number.is_finite():
        raise ValueError(tr("it is not finite"))
    return number


def _coerce(value: Any, vtype: PolicyValueKind | str) -> Any:
    vtype = PolicyValueKind(vtype)
    if vtype is PolicyValueKind.NUMBER:
        return _num(value)
    if vtype is PolicyValueKind.STRING:
        if not isinstance(value, str) or len(value) > 64:
            raise ValueError(tr("it must be a text of up to 64 characters"))
        return value
    if not isinstance(value, bool):
        raise ValueError(tr("it must be true or false"))
    return value


def validate_context(
    scope: PolicyScope | str, context: Mapping[str, Any]
) -> dict[str, Any]:
    """Validate and normalize a user-provided simulation context for a policy scope."""
    try:
        scope = PolicyScope(scope)
    except ValueError:
        raise PolicyValidationError(
            [tr("Unknown policy scope `{scope}`", scope=scope)]
        ) from None
    spec = SCOPES[scope]
    errors: list[str] = []
    normalized: dict[str, Any] = {}
    for name, value in context.items():
        value_type = spec.variables.get(name)
        if value_type is None:
            errors.append(
                tr(
                    "Unknown variable `{name}` for scope `{scope}`",
                    name=name,
                    scope=scope,
                )
            )
            continue
        try:
            normalized[name] = _coerce(value, value_type)
        except (ValueError, InvalidOperation) as exc:
            errors.append(f"`{name}`: {exc}")
    if errors:
        raise PolicyValidationError(errors)
    return normalized


def _try(value: Any, vtype: PolicyValueKind | str) -> tuple[bool, str]:
    try:
        _coerce(value, vtype)
    except (ValueError, InvalidOperation) as exc:
        return False, str(exc)
    return True, ""


def _check_node(
    node: sc.Condition,
    spec: ScopeSpec,
    path: str,
    errors: list[str],
    depth: int,
    counter: list[int],
) -> None:
    counter[0] += 1
    if counter[0] > MAX_NODES:
        if counter[0] == MAX_NODES + 1:
            errors.append(tr("Too many conditions (maximum {limit})", limit=MAX_NODES))
        return
    if depth > MAX_DEPTH:
        errors.append(
            tr(
                "{path}: too many levels (maximum {limit})",
                path=path,
                limit=MAX_DEPTH,
            )
        )
        return
    for key, items in (("all", node.all), ("any", node.any)):
        if items is not None:
            for i, child in enumerate(items):
                _check_node(
                    child, spec, f"{path}.{key}[{i}]", errors, depth + 1, counter
                )
            return
    if node.not_ is not None:
        _check_node(node.not_, spec, f"{path}.not", errors, depth + 1, counter)
        return
    vtype = spec.variables.get(node.var or "")
    if vtype is None:
        errors.append(
            tr(
                "{path}: variable `{variable}` does not exist in this scope",
                path=path,
                variable=node.var,
            )
        )
        return
    try:
        op = ConditionOperator(node.op)
    except ValueError:
        errors.append(
            tr("{path}: unknown operator `{operator}`", path=path, operator=node.op)
        )
        return
    if op not in _OPS[vtype]:
        errors.append(
            tr(
                "{path}: operator `{operator}` is not valid for {type} (valid ones: {valid})",
                path=path,
                operator=node.op,
                type=vtype,
                valid=", ".join(sorted(_OPS[vtype])),
            )
        )
        return
    if op in (ConditionOperator.IN, ConditionOperator.NOT_IN):
        if (
            not isinstance(node.value, list)
            or not node.value
            or len(node.value) > MAX_VALUES
        ):
            errors.append(
                tr(
                    "{path}: `value` must be a list of 1 to {limit} items",
                    path=path,
                    limit=MAX_VALUES,
                )
            )
            return
        values = node.value
    else:
        values = [node.value]
    for v in values:
        ok, why = _try(v, vtype)
        if not ok:
            errors.append(
                tr(
                    "{path}: value {value!r} incompatible with {type} ({reason})",
                    path=path,
                    value=v,
                    type=vtype,
                    reason=why,
                )
            )


def _effect_name(effect: Any) -> PolicyEffect:
    return PolicyEffect(type(effect).__name__.lower())


def _check_effect(
    effect: Any, scope: PolicyScope, spec: ScopeSpec, path: str, errors: list[str]
) -> None:
    name = _effect_name(effect)
    if scope not in _EFFECT_SCOPES[name]:
        errors.append(
            tr(
                "{path}: `{name}` is not available in scope `{scope}`",
                path=path,
                name=name,
                scope=scope,
            )
        )
        return
    if isinstance(effect, (sc.Tax, sc.Tariff, sc.Subsidy)):
        if (
            effect.base is not None
            and spec.variables.get(effect.base) is not PolicyValueKind.NUMBER
        ):
            errors.append(
                tr(
                    "{path}.base: `{base}` is not a numeric variable in this scope",
                    path=path,
                    base=effect.base,
                )
            )
        if effect.fixed is None and effect.base is None and spec.default_base is None:
            errors.append(
                tr("{path}: this scope has no default base; specify `base`", path=path)
            )
    elif isinstance(effect, sc.Limit):
        if spec.variables.get(effect.var) is not PolicyValueKind.NUMBER:
            errors.append(
                tr("{path}.var: must be a numeric variable in this scope", path=path)
            )


# --------------------------------------------------------------------------- evaluation


def _eval_node(node: sc.Condition, ctx: Mapping[str, Any], spec: ScopeSpec) -> bool:
    if node.all is not None:
        return all(_eval_node(c, ctx, spec) for c in node.all)
    if node.any is not None:
        return any(_eval_node(c, ctx, spec) for c in node.any)
    if node.not_ is not None:
        return not _eval_node(node.not_, ctx, spec)
    var, raw_op = node.var or "", node.op
    try:
        op = ConditionOperator(raw_op)
    except ValueError:
        return False
    if var not in ctx:
        return False  # An unavailable variable does not satisfy the condition.
    vtype = spec.variables[var]
    try:
        left = (
            _coerce(ctx[var], vtype)
            if vtype is not PolicyValueKind.STRING
            else str(ctx[var])
        )
        if op in (ConditionOperator.IN, ConditionOperator.NOT_IN):
            hit = left in [_coerce(v, vtype) for v in node.value]
            return hit if op is ConditionOperator.IN else not hit
        right = _coerce(node.value, vtype)
    except (ValueError, InvalidOperation):
        return False
    match op:
        case ConditionOperator.EQ:
            return left == right
        case ConditionOperator.NE:
            return left != right
        case ConditionOperator.GT:
            return left > right
        case ConditionOperator.GTE:
            return left >= right
        case ConditionOperator.LT:
            return left < right
        case ConditionOperator.LTE:
            return left <= right
    return False


def _compute(
    effect: sc.Tax | sc.Tariff | sc.Subsidy, ctx: Mapping[str, Any], spec: ScopeSpec
) -> int:
    if effect.fixed is not None:
        return effect.fixed
    base_var = effect.base or spec.default_base
    try:
        base = _num(ctx.get(base_var, 0)) if base_var else Decimal(0)
    except (ValueError, InvalidOperation):
        return 0
    if base <= 0:
        return 0
    if effect.rate is not None:
        return quantize(base * effect.rate)
    brackets = effect.brackets or []
    if (
        effect.bracket_mode is not None
        and BracketMode(effect.bracket_mode) is BracketMode.FLAT
    ):
        for b in brackets:
            if b.up_to is None or base <= b.up_to:
                return quantize(base * b.rate)
        return 0
    total, lower = Decimal(0), Decimal(0)
    for b in brackets:
        upper = base if b.up_to is None else min(base, b.up_to)
        if upper > lower:
            total += (upper - lower) * b.rate
        if b.up_to is None or base <= b.up_to:
            break
        lower = b.up_to
    return quantize(total)


def evaluate(
    policies: Sequence[PolicyDef],
    scope: PolicyScope | str,
    ctx: Mapping[str, Any],
    *,
    cycle: int | None = None,
) -> Evaluation:
    """Evaluate applicable policies in explicit order: descending priority, then ascending ID.

    Exemptions are resolved last by tag, so their result does not depend on the order.
    """
    scope = PolicyScope(scope)
    spec = SCOPES[scope]
    result = Evaluation()
    exempt: set[str] = set()

    def in_force(p: PolicyDef) -> bool:
        if not p.active or p.scope is not scope:
            return False
        if cycle is None:
            return True
        return (p.valid_from_cycle is None or cycle >= p.valid_from_cycle) and (
            p.valid_until_cycle is None or cycle <= p.valid_until_cycle
        )

    for p in sorted(
        (p for p in policies if in_force(p)), key=lambda p: (-p.priority, p.id)
    ):
        d = p.definition
        matched = _eval_node(d.when, ctx, spec) if d.when is not None else True
        applied = AppliedPolicy(p.id, p.version, p.name, matched)
        result.applied.append(applied)
        if not matched:
            continue
        for effect in d.effects:
            if isinstance(effect, (sc.Tax, sc.Tariff, sc.Subsidy)):
                name = _effect_name(effect)
                amount = _compute(effect, ctx, spec)
                if amount <= 0:
                    applied.notes.append(tr("{name} amount is 0", name=name))
                    continue
                if isinstance(effect, sc.Tariff):
                    borne = (
                        ChargeBearer.PAYER
                        if scope is PolicyScope.IMPORT
                        else ChargeBearer.PAYEE
                    )
                elif isinstance(effect, sc.Subsidy):
                    borne = ChargeBearer.PAYEE
                else:
                    borne = (
                        ChargeBearer(effect.borne_by)
                        if effect.borne_by is not None
                        else ChargeBearer.PAYEE
                    )
                label = effect.label or p.name
                result.charges.append(
                    Charge(p.id, name, amount, borne, effect.tag, label)
                )
                applied.notes.append(f"{label}: {amount}")
            elif isinstance(effect, sc.Prohibit):
                result.denials.append(
                    effect.message or tr("Prohibited by “{name}”", name=p.name)
                )
            elif isinstance(effect, sc.Limit):
                try:
                    value = _num(ctx.get(effect.var, 0))
                except (ValueError, InvalidOperation):
                    continue
                if effect.max is not None and value > effect.max:
                    result.denials.append(
                        effect.message
                        or tr(
                            "{variable} exceeds the maximum of {limit} (“{name}”)",
                            variable=effect.var,
                            limit=effect.max,
                            name=p.name,
                        )
                    )
                if effect.min is not None and value < effect.min:
                    result.denials.append(
                        effect.message
                        or tr(
                            "{variable} is below the minimum of {limit} (“{name}”)",
                            variable=effect.var,
                            limit=effect.min,
                            name=p.name,
                        )
                    )
            elif isinstance(effect, sc.Exempt):
                exempt.update(effect.tags)

    if exempt:
        kept: list[Charge] = []
        for c in result.charges:
            if c.kind is not PolicyEffect.SUBSIDY and c.tag in exempt:
                result.exempted.append(f"{c.label} (etiqueta {c.tag})")
            else:
                kept.append(c)
        result.charges = kept
    result.allowed = not result.denials
    return result

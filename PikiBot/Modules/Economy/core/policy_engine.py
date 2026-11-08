"""
PikiBot Noncommercial License 1.1.0

(c) Copyright 2026-present, DA-344
"""

# Motor de políticas: declarativo, determinista y sin acceso a la base de datos ni a Discord.
# El formato (estructura, tipos, rangos, campos desconocidos) lo valida msgspec (core/schemas.py); aquí solo vive la validación
# semántica que depende del ámbito y la evaluación. Nunca se ejecuta código aportado por usuarios.
# Los importes están en unidades menores de la moneda.

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from decimal import Decimal, InvalidOperation
from typing import Any

import msgspec

from . import schemas as sc
from .errors import PolicyValidationError
from .money import quantize

__all__ = (
    "SCOPES",
    "AppliedPolicy",
    "Charge",
    "Evaluation",
    "PolicyDef",
    "ScopeSpec",
    "coerce_definition",
    "evaluate",
    "parse_definition",
    "validate_definition",
)

MAX_DEPTH = 8
MAX_NODES = 64
MAX_VALUES = 64


@dataclass(frozen=True, slots=True)
class ScopeSpec:
    description: str
    variables: Mapping[str, str]
    default_base: str | None


_GOOD = {"good.key": "string", "good.category": "string", "good.sector": "string"}
_TRADE = {"amount": "number", "quantity": "number", "unit_price": "number", **_GOOD}

SCOPES: dict[str, ScopeSpec] = {
    "transaction": ScopeSpec(
        "Venta en el mercado nacional",
        {**_TRADE, "seller.kind": "string", "seller.company_type": "string", "seller.has_license": "bool", "buyer.kind": "string"},
        "amount",
    ),
    "import": ScopeSpec(
        "Importación (país comprador)",
        {**_TRADE, "origin.country_id": "number", "destination.country_id": "number", "buyer.kind": "string"},
        "amount",
    ),
    "export": ScopeSpec(
        "Exportación (país vendedor)",
        {**_TRADE, "origin.country_id": "number", "destination.country_id": "number", "seller.company_type": "string", "seller.has_license": "bool"},
        "amount",
    ),
    "company_period": ScopeSpec(
        "Cierre periódico de una empresa",
        {
            "gross_income": "number", "costs": "number", "profit": "number", "workers": "number",
            "company.sector": "string", "company.type": "string", "company.has_license": "bool",
        },
        "profit",
    ),
    "labor": ScopeSpec(
        "Pago de un salario",
        {
            "wage": "number", "hours_per_cycle": "number", "shifts_per_cycle": "number", "hourly_wage": "number",
            "company.sector": "string", "company.type": "string",
        },
        "wage",
    ),
    "activity": ScopeSpec(
        "Actividad económica (producción, creación de empresas)",
        {
            "activity": "string", "company.sector": "string", "company.type": "string", "company.has_license": "bool",
            "recipe.key": "string", "runs": "number",
        },
        None,
    ),
}

_OPS: dict[str, frozenset[str]] = {
    "number": frozenset({"eq", "ne", "gt", "gte", "lt", "lte", "in", "not_in"}),
    "string": frozenset({"eq", "ne", "in", "not_in"}),
    "bool": frozenset({"eq", "ne"}),
}

_EFFECT_SCOPES: dict[str, frozenset[str]] = {
    "tax": frozenset({"transaction", "company_period", "labor"}),
    "tariff": frozenset({"import", "export"}),
    "subsidy": frozenset({"transaction", "company_period", "labor"}),
    "prohibit": frozenset(SCOPES),
    "limit": frozenset(SCOPES),
    "exempt": frozenset(SCOPES),
}


# --------------------------------------------------------------------------- tipos de resultado


@dataclass(frozen=True, slots=True)
class PolicyDef:
    id: int
    name: str
    scope: str
    priority: int
    version: int
    definition: sc.PolicyDefinition
    active: bool = True
    valid_from_cycle: int | None = None
    valid_until_cycle: int | None = None


@dataclass(frozen=True, slots=True)
class Charge:
    policy_id: int
    kind: str  # tax | tariff | subsidy
    amount: int
    borne_by: str  # payee | payer
    tag: str | None
    label: str


@dataclass(slots=True)
class AppliedPolicy:
    policy_id: int
    version: int
    name: str
    matched: bool
    notes: list[str] = field(default_factory=list)


@dataclass(slots=True)
class Evaluation:
    allowed: bool = True
    denials: list[str] = field(default_factory=list)
    charges: list[Charge] = field(default_factory=list)
    exempted: list[str] = field(default_factory=list)
    applied: list[AppliedPolicy] = field(default_factory=list)

    def total(self, kind: str, borne_by: str | None = None) -> int:
        return sum(c.amount for c in self.charges if c.kind == kind and (borne_by is None or c.borne_by == borne_by))

    def explain(self, fmt: Any = str) -> str:
        """Explicación legible del resultado. ``fmt`` formatea importes."""
        lines: list[str] = []
        for a in self.applied:
            if a.matched:
                lines.append(f"• «{a.name}» (v{a.version}) se aplicó" + (": " + "; ".join(a.notes) if a.notes else ""))
        for c in self.charges:
            sign = "+" if c.kind == "subsidy" else "-" if c.borne_by == "payee" else "+"
            lines.append(f"  {c.label} [{c.kind}] {sign}{fmt(c.amount)} (a cargo del {'receptor' if c.borne_by == 'payee' else 'pagador'})")
        lines += [f"  Exento: {e}" for e in self.exempted]
        lines += [f"  ⛔ {d}" for d in self.denials]
        return "\n".join(lines) if lines else "Ninguna política aplicable."

    def to_outcome(self, policy_id: int | None = None) -> sc.Outcome:
        return sc.Outcome(
            allowed=self.allowed, denials=list(self.denials), exempted=list(self.exempted),
            charges=[sc.ChargeRecord(c.kind, c.amount, c.borne_by, c.label, c.tag) for c in self.charges if policy_id is None or c.policy_id == policy_id],
        )


# --------------------------------------------------------------------------- análisis con msgspec


def _format_error(exc: Exception) -> str:
    return str(exc)


def parse_definition(raw: str | bytes) -> sc.PolicyDefinition:
    """Decodifica y valida (estructura, tipos, rangos) el JSON de una política con ``msgspec``."""
    try:
        return msgspec.json.decode(raw, type=sc.PolicyDefinition)
    except (msgspec.ValidationError, msgspec.DecodeError) as exc:
        raise PolicyValidationError([_format_error(exc)]) from None


def coerce_definition(obj: Any) -> sc.PolicyDefinition:
    """Igual que :func:`parse_definition` pero desde estructuras ya en memoria (plantillas, asistente, base de datos)."""
    if isinstance(obj, sc.PolicyDefinition):
        return obj
    try:
        return msgspec.convert(obj, sc.PolicyDefinition)
    except (msgspec.ValidationError, TypeError) as exc:
        raise PolicyValidationError([_format_error(exc)]) from None


# --------------------------------------------------------------------------- validación semántica


def validate_definition(scope: str, definition: Any) -> list[str]:
    """Errores de una política en un ámbito (lista vacía = válida). Nunca lanza."""
    spec = SCOPES.get(scope)
    if spec is None:
        return [f"Ámbito desconocido `{scope}`. Válidos: {', '.join(SCOPES)}"]
    try:
        d = coerce_definition(definition) if not isinstance(definition, (str, bytes)) else parse_definition(definition)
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
        raise ValueError("bool no es numérico")
    if isinstance(value, Decimal):
        number = value
    elif isinstance(value, (int, float)):
        number = Decimal(str(value))
    elif isinstance(value, str):
        number = Decimal(value.strip())
    else:
        raise ValueError("tipo no numérico")
    if not number.is_finite():
        raise ValueError("no finito")
    return number


def _coerce(value: Any, vtype: str) -> Any:
    if vtype == "number":
        return _num(value)
    if vtype == "string":
        if not isinstance(value, str) or len(value) > 64:
            raise ValueError("se esperaba texto (≤64)")
        return value
    if not isinstance(value, bool):
        raise ValueError("se esperaba true/false")
    return value


def _try(value: Any, vtype: str) -> tuple[bool, str]:
    try:
        _coerce(value, vtype)
    except (ValueError, InvalidOperation) as exc:
        return False, str(exc)
    return True, ""


def _check_node(node: sc.Condition, spec: ScopeSpec, path: str, errors: list[str], depth: int, counter: list[int]) -> None:
    counter[0] += 1
    if counter[0] > MAX_NODES:
        if counter[0] == MAX_NODES + 1:
            errors.append(f"Demasiadas condiciones (máximo {MAX_NODES})")
        return
    if depth > MAX_DEPTH:
        errors.append(f"{path}: anidación excesiva (máximo {MAX_DEPTH})")
        return
    for key, items in (("all", node.all), ("any", node.any)):
        if items is not None:
            for i, child in enumerate(items):
                _check_node(child, spec, f"{path}.{key}[{i}]", errors, depth + 1, counter)
            return
    if node.not_ is not None:
        _check_node(node.not_, spec, f"{path}.not", errors, depth + 1, counter)
        return
    vtype = spec.variables.get(node.var or "")
    if vtype is None:
        errors.append(f"{path}: variable `{node.var}` inexistente en este ámbito")
        return
    if node.op not in _OPS[vtype]:
        errors.append(f"{path}: operador `{node.op}` no válido para {vtype} (válidos: {', '.join(sorted(_OPS[vtype]))})")
        return
    if node.op in ("in", "not_in"):
        if not isinstance(node.value, list) or not node.value or len(node.value) > MAX_VALUES:
            errors.append(f"{path}: `value` debe ser una lista de 1 a {MAX_VALUES} elementos")
            return
        values = node.value
    else:
        values = [node.value]
    for v in values:
        ok, why = _try(v, vtype)
        if not ok:
            errors.append(f"{path}: valor {v!r} incompatible con {vtype} ({why})")


def _effect_name(effect: Any) -> str:
    return type(effect).__name__.lower()


def _check_effect(effect: Any, scope: str, spec: ScopeSpec, path: str, errors: list[str]) -> None:
    name = _effect_name(effect)
    if scope not in _EFFECT_SCOPES[name]:
        errors.append(f"{path}: `{name}` no está disponible en el ámbito `{scope}`")
        return
    if isinstance(effect, (sc.Tax, sc.Tariff, sc.Subsidy)):
        if effect.base is not None and spec.variables.get(effect.base) != "number":
            errors.append(f"{path}.base: `{effect.base}` no es una variable numérica del ámbito")
        if effect.fixed is None and effect.base is None and spec.default_base is None:
            errors.append(f"{path}: este ámbito no tiene base por defecto; indique `base`")
    elif isinstance(effect, sc.Limit):
        if spec.variables.get(effect.var) != "number":
            errors.append(f"{path}.var: debe ser una variable numérica del ámbito")


# --------------------------------------------------------------------------- evaluación


def _eval_node(node: sc.Condition, ctx: Mapping[str, Any], spec: ScopeSpec) -> bool:
    if node.all is not None:
        return all(_eval_node(c, ctx, spec) for c in node.all)
    if node.any is not None:
        return any(_eval_node(c, ctx, spec) for c in node.any)
    if node.not_ is not None:
        return not _eval_node(node.not_, ctx, spec)
    var, op = node.var or "", node.op
    if var not in ctx:
        return False  # variable no disponible: la condición no se cumple
    vtype = spec.variables[var]
    try:
        left = _coerce(ctx[var], vtype) if vtype != "string" else str(ctx[var])
        if op in ("in", "not_in"):
            hit = left in [_coerce(v, vtype) for v in node.value]
            return hit if op == "in" else not hit
        right = _coerce(node.value, vtype)
    except (ValueError, InvalidOperation):
        return False
    match op:
        case "eq":
            return left == right
        case "ne":
            return left != right
        case "gt":
            return left > right
        case "gte":
            return left >= right
        case "lt":
            return left < right
        case "lte":
            return left <= right
    return False


def _compute(effect: sc.Tax | sc.Tariff | sc.Subsidy, ctx: Mapping[str, Any], spec: ScopeSpec) -> int:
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
    if effect.bracket_mode == "flat":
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
    policies: Sequence[PolicyDef], scope: str, ctx: Mapping[str, Any], *, cycle: int | None = None
) -> Evaluation:
    """Evalúa las políticas aplicables. Orden explícito: prioridad descendente y luego id.

    Las exenciones se resuelven al final por etiqueta, por lo que no dependen del orden.
    """
    spec = SCOPES[scope]
    result = Evaluation()
    exempt: set[str] = set()

    def in_force(p: PolicyDef) -> bool:
        if not p.active or p.scope != scope:
            return False
        if cycle is None:
            return True
        return (p.valid_from_cycle is None or cycle >= p.valid_from_cycle) and (
            p.valid_until_cycle is None or cycle <= p.valid_until_cycle
        )

    for p in sorted((p for p in policies if in_force(p)), key=lambda p: (-p.priority, p.id)):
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
                    applied.notes.append(f"{name} de importe 0")
                    continue
                if isinstance(effect, sc.Tariff):
                    borne = "payer" if scope == "import" else "payee"
                elif isinstance(effect, sc.Subsidy):
                    borne = "payee"
                else:
                    borne = effect.borne_by or "payee"
                label = effect.label or p.name
                result.charges.append(Charge(p.id, name, amount, borne, effect.tag, label))
                applied.notes.append(f"{label}: {amount}")
            elif isinstance(effect, sc.Prohibit):
                result.denials.append(effect.message or f"Prohibido por «{p.name}»")
            elif isinstance(effect, sc.Limit):
                try:
                    value = _num(ctx.get(effect.var, 0))
                except (ValueError, InvalidOperation):
                    continue
                if effect.max is not None and value > effect.max:
                    result.denials.append(effect.message or f"{effect.var} supera el máximo {effect.max} («{p.name}»)")
                if effect.min is not None and value < effect.min:
                    result.denials.append(effect.message or f"{effect.var} no alcanza el mínimo {effect.min} («{p.name}»)")
            elif isinstance(effect, sc.Exempt):
                exempt.update(effect.tags)

    if exempt:
        kept: list[Charge] = []
        for c in result.charges:
            if c.kind != "subsidy" and c.tag in exempt:
                result.exempted.append(f"{c.label} (etiqueta {c.tag})")
            else:
                kept.append(c)
        result.charges = kept
    result.allowed = not result.denials
    return result

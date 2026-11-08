"""
PikiBot Noncommercial License 1.1.0

(c) Copyright 2026-present, DA-344
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from typing import Any

from .errors import InvalidInput
from .money import to_minor

__all__ = (
    "RULES",
    "RuleSpec",
    "Rules",
    "describe",
    "effective_requirements",
    "parse_rule",
)


@dataclass(frozen=True, slots=True)
class RuleSpec:
    """Decreto configurable por cada país. ``min``/``max`` son topes de la plataforma (anti-abuso)."""

    key: str
    kind: str  # int | bool | money | pct | idlist
    default: Any
    description: str
    min: Any = None
    max: Any = None
    id: int | None = None  # id de la fila ``eco_rule_def`` cuando la definición viene de la base de datos


def _r(*specs: RuleSpec) -> dict[str, RuleSpec]:
    return {s.key: s for s in specs}


RULES: dict[str, RuleSpec] = _r(
    # ---- trabajo
    RuleSpec("labor.max_shifts_per_cycle", "int", 3, "Turnos máximos que un trabajador puede hacer por ciclo (día)", 1, 10),
    RuleSpec("labor.max_hours_per_cycle", "int", 10, "Horas máximas de trabajo por trabajador y ciclo (todas sus empresas)", 1, 24),
    RuleSpec("labor.max_hours_per_shift", "int", 8, "Duración máxima de un turno (horas)", 1, 12),
    RuleSpec("labor.min_wage_per_hour", "money", 0, "Salario mínimo por hora trabajada", 0, 10**12),
    RuleSpec("labor.max_jobs_per_citizen", "int", 5, "Empleos simultáneos por ciudadano", 1, 20),
    RuleSpec("labor.max_workers_per_company", "int", 50, "Trabajadores máximos por empresa", 1, 500),
    # ---- empresas y producción
    RuleSpec("business.max_companies_per_citizen", "int", 3, "Empresas por ciudadano", 1, 20),
    RuleSpec("business.creation_fee", "money", 0, "Tasa de creación de empresa (va al Tesoro)", 0, 10**12),
    RuleSpec("production.base_runs", "int", 1, "Producciones base por empresa y ciclo", 0, 20),
    RuleSpec("production.runs_per_worker", "int", 1, "Producciones extra por trabajador activo y ciclo", 0, 10),
    # ---- mercado y comercio
    RuleSpec("market.max_offers_per_seller", "int", 10, "Ofertas abiertas por vendedor", 1, 100),
    RuleSpec("market.listing_fee_rate", "pct", Decimal("0"), "Tasa de publicación (% del valor ofertado, al Tesoro)", Decimal("0"), Decimal("0.10")),
    RuleSpec("trade.enabled", "bool", True, "Permite el comercio internacional", None, None),
    RuleSpec("trade.embargo", "idlist", [], "IDs de servidor (país) con los que no se comercia", None, None),
    RuleSpec("trade.import_freight_rate", "pct", Decimal("0.03"), "Coste logístico de importación (% del valor, al Tesoro)", Decimal("0"), Decimal("0.20")),
    # ---- ciudadanía y gobierno
    RuleSpec("citizen.registration_open", "bool", True, "Permite nuevos registros de ciudadanos", None, None),
    RuleSpec("gov.term_cycles", "int", 14, "Duración del mandato (ciclos) si el gobierno es electo", 3, 365),
    RuleSpec("gov.election_cycles", "int", 3, "Duración de una elección (ciclos)", 1, 30),
    RuleSpec("gov.referendum_cycles", "int", 3, "Duración de un referéndum (ciclos)", 1, 30),
    RuleSpec("gov.referendum_quorum", "pct", Decimal("0.2"), "Participación mínima en un referéndum", Decimal("0"), Decimal("1")),
    RuleSpec("gov.referendum_threshold", "pct", Decimal("0.5"), "Proporción de síes necesaria (se exige estrictamente más)", Decimal("0.3"), Decimal("0.9")),
    # ---- finanzas
    RuleSpec("bank.garnish_rate", "pct", Decimal("0.2"), "% de la recaudación del ciclo que se destina a deudas en impago", Decimal("0"), Decimal("0.5")),
)


class Rules:
    """Valores vigentes de los decretos de un país (los no decretados usan el valor por defecto de su definición).

    Las definiciones (``specs``) vienen de la tabla ``eco_rule_def``; sin base de datos (pruebas) se usan las de ``RULES``.
    """

    def __init__(self, values: Mapping[str, Any] | None = None, specs: Mapping[str, RuleSpec] | None = None) -> None:
        self._values = dict(values or {})
        self.specs: Mapping[str, RuleSpec] = specs if specs is not None else RULES

    def spec(self, key: str) -> RuleSpec:
        if key not in self.specs:
            raise InvalidInput("Decreto desconocido. Usa `gov decrees` para ver la lista.")
        return self.specs[key]

    def __getitem__(self, key: str) -> Any:
        spec = self.specs[key]
        value = self._values.get(key, spec.default)
        return Decimal(str(value)) if spec.kind == "pct" else value

    def is_set(self, key: str) -> bool:
        return key in self._values


_TRUE = {"true", "yes", "si", "sí", "on", "1", "activar", "abierto"}
_FALSE = {"false", "no", "off", "0", "desactivar", "cerrado"}


def parse_rule(spec: RuleSpec, text: str, decimals: int) -> Any:
    """Convierte y valida el texto de un decreto según su tipo y los topes de la plataforma."""
    raw = text.strip()
    try:
        if spec.kind == "bool":
            low = raw.lower()
            if low in _TRUE:
                return True
            if low in _FALSE:
                return False
            raise InvalidInput("Usa sí/no.")
        if spec.kind == "int":
            value: Any = int(raw)
        elif spec.kind == "money":
            value = to_minor(raw, decimals)
        elif spec.kind == "pct":
            value = Decimal(raw[:-1]) / 100 if raw.endswith("%") else Decimal(raw)
            if not value.is_finite():
                raise InvalidInput("Valor no finito.")
        elif spec.kind == "idlist":
            if raw.lower() in ("", "none", "ninguno", "[]"):
                return []
            value = sorted({int(p) for p in raw.replace(";", ",").split(",") if p.strip()})
            if len(value) > 50:
                raise InvalidInput("Máximo 50 elementos.")
            return value
        else:  # pragma: no cover
            raise InvalidInput("Tipo de decreto desconocido.")
    except (ValueError, InvalidOperation):
        raise InvalidInput(f"Valor inválido para `{spec.key}`.") from None
    if spec.min is not None and value < spec.min or spec.max is not None and value > spec.max:
        shown = (lambda v: str(v)) if spec.kind != "pct" else (lambda v: f"{Decimal(v) * 100:g}%")
        raise InvalidInput(f"`{spec.key}` debe estar entre {shown(spec.min)} y {shown(spec.max)} (tope de la plataforma).")
    return str(value) if spec.kind == "pct" else value


def describe(spec: RuleSpec, value: Any, fmt: Callable[[int], str]) -> str:
    if spec.kind == "money":
        return fmt(int(value))
    if spec.kind == "pct":
        return f"{Decimal(str(value)) * 100:g}%"
    if spec.kind == "bool":
        return "sí" if value else "no"
    if spec.kind == "idlist":
        return ", ".join(map(str, value)) or "ninguno"
    return str(value)


def effective_requirements(shifts_required: int, hours_per_shift: int, wage: int, rules: Rules) -> tuple[int, int]:
    """Aplica la legislación laboral vigente a un contrato existente.

    Devuelve ``(turnos_exigibles, salario_efectivo)``: si el decreto baja los límites de turnos u horas, los turnos
    exigibles se reducen (mínimo 1); si sube el salario mínimo por hora, el salario efectivo se eleva.
    """
    by_hours = max(1, rules["labor.max_hours_per_cycle"] // max(hours_per_shift, 1))
    required = max(1, min(shifts_required, rules["labor.max_shifts_per_cycle"], by_hours))
    floor = rules["labor.min_wage_per_hour"] * hours_per_shift * required
    return required, max(wage, floor)

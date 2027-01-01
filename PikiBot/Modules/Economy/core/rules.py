"""
PikiBot Noncommercial License 1.1.0

(c) Copyright 2026-present, DA-344
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from decimal import Decimal, InvalidOperation
from typing import Any

import msgspec

from .enums import RuleKind
from .errors import InvalidInput
from .i18n import N_, tr
from .money import to_minor

__all__ = (
    "MAX_WORK_HOURS_PER_DAY",
    "RULES",
    "RuleKind",
    "RuleSpec",
    "Rules",
    "describe",
    "effective_requirements",
    "parse_rule",
)

MAX_WORK_HOURS_PER_DAY = 19


class RuleSpec(msgspec.Struct, frozen=True):
    """A decree configurable by each country. ``min``/``max`` are platform-wide limits that prevent abuse."""

    key: str
    kind: RuleKind
    default: Any
    description: str
    min: Any = None
    max: Any = None
    id: int | None = (
        None  # ID of the ``eco_rule_def`` row when the definition comes from the database.
    )

    def __post_init__(self) -> None:
        # Keep accepting database values and older callers that still pass the wire-format string.
        object.__setattr__(self, "kind", RuleKind(self.kind))


def _r(*specs: RuleSpec) -> dict[str, RuleSpec]:
    return {s.key: s for s in specs}


RULES: dict[str, RuleSpec] = _r(
    # ---- labor
    RuleSpec(
        "labor.max_shifts_per_cycle",
        RuleKind.INT,
        3,
        N_("Maximum shifts a worker can work per cycle (day)"),
        1,
        10,
    ),
    RuleSpec(
        "labor.max_hours_per_cycle",
        RuleKind.INT,
        10,
        N_(
            "Maximum work hours per worker per day across all jobs (at least 5 hours must be free)"
        ),
        1,
        MAX_WORK_HOURS_PER_DAY,
    ),
    RuleSpec(
        "labor.max_hours_per_shift",
        RuleKind.INT,
        8,
        N_("Maximum shift length in hours"),
        1,
        12,
    ),
    RuleSpec(
        "labor.min_wage_per_hour",
        RuleKind.MONEY,
        0,
        N_("Minimum wage per hour worked"),
        0,
        10**12,
    ),
    RuleSpec(
        "labor.max_jobs_per_citizen",
        RuleKind.INT,
        5,
        N_("Maximum concurrent jobs per citizen"),
        1,
        20,
    ),
    RuleSpec(
        "labor.max_workers_per_company",
        RuleKind.INT,
        50,
        N_("Maximum workers per company"),
        1,
        500,
    ),
    # ---- companies and production
    RuleSpec(
        "business.max_companies_per_citizen",
        RuleKind.INT,
        3,
        N_("Maximum companies per citizen"),
        1,
        20,
    ),
    RuleSpec(
        "business.createstestion_fee",
        RuleKind.MONEY,
        0,
        N_("Company creation fee (paid to the treasury)"),
        0,
        10**12,
    ),
    RuleSpec(
        "production.base_runs",
        RuleKind.INT,
        1,
        N_("Base production runs per company and cycle"),
        0,
        20,
    ),
    RuleSpec(
        "production.runs_per_worker",
        RuleKind.INT,
        1,
        N_("Additional production runs per active worker and cycle"),
        0,
        10,
    ),
    # ---- market and trade
    RuleSpec(
        "market.max_offers_per_seller",
        RuleKind.INT,
        10,
        N_("Maximum open offers per seller"),
        1,
        100,
    ),
    RuleSpec(
        "market.listing_fee_rate",
        RuleKind.PCT,
        Decimal("0"),
        N_("Listing fee as a share of the offered value (paid to the treasury)"),
        Decimal("0"),
        Decimal("0.10"),
    ),
    RuleSpec(
        "trade.enabled", RuleKind.BOOL, True, N_("Allow cross-server trade"), None, None
    ),
    RuleSpec(
        "trade.embargo",
        RuleKind.IDLIST,
        [],
        N_("Server IDs (countries) this country cannot trade with"),
        None,
        None,
    ),
    RuleSpec(
        "trade.import_freight_rate",
        RuleKind.PCT,
        Decimal("0.03"),
        N_("Import logistics cost as a share of value (paid to the treasury)"),
        Decimal("0"),
        Decimal("0.20"),
    ),
    # ---- citizenship and government
    RuleSpec(
        "citizen.registration_open",
        RuleKind.BOOL,
        True,
        N_("Allow new citizen registrations"),
        None,
        None,
    ),
    RuleSpec(
        "gov.term_cycles",
        RuleKind.INT,
        14,
        N_("Term duration in cycles when the government is elected"),
        3,
        365,
    ),
    RuleSpec(
        "gov.election_cycles", RuleKind.INT, 3, N_("Election duration in cycles"), 1, 30
    ),
    RuleSpec(
        "gov.referendum_cycles",
        RuleKind.INT,
        3,
        N_("Referendum duration in cycles"),
        1,
        30,
    ),
    RuleSpec(
        "gov.referendum_quorum",
        RuleKind.PCT,
        Decimal("0.2"),
        N_("Minimum participation in a referendum"),
        Decimal("0"),
        Decimal("1"),
    ),
    RuleSpec(
        "gov.referendum_threshold",
        RuleKind.PCT,
        Decimal("0.5"),
        N_("Required share of yes votes (strictly more than this threshold)"),
        Decimal("0.3"),
        Decimal("0.9"),
    ),
    # ---- finance
    RuleSpec(
        "bank.garnish_rate",
        RuleKind.PCT,
        Decimal("0.2"),
        N_("Share of cycle revenue allocated to debts in default"),
        Decimal("0"),
        Decimal("0.5"),
    ),
)


class Rules:
    """Current decree values for a country (undecreed values use the default from their definition).

    Definitions (``specs``) come from ``eco_rule_def``; without a database (e.g. in tests), use ``RULES``.
    """

    def __init__(
        self,
        values: Mapping[str, Any] | None = None,
        specs: Mapping[str, RuleSpec] | None = None,
    ) -> None:
        self._values = dict(values or {})
        self.specs: Mapping[str, RuleSpec] = dict(RULES) | dict(specs or {})

    def spec(self, key: str) -> RuleSpec:
        if key not in self.specs:
            raise InvalidInput(
                tr("Unknown decree. Use `gov decrees list` to see the list.")
            )
        return self.specs[key]

    def __getitem__(self, key: str) -> Any:
        spec = self.specs[key]
        value = self._values.get(key, spec.default)
        if key == "labor.max_hours_per_cycle":
            value = min(value, MAX_WORK_HOURS_PER_DAY)
        return Decimal(str(value)) if spec.kind is RuleKind.PCT else value

    def is_set(self, key: str) -> bool:
        return key in self._values


_TRUE = {"true", "yes", "on", "1", "activate", "open"}
_FALSE = {"false", "no", "off", "0", "desactivate", "closed"}


def parse_rule(spec: RuleSpec, text: str, decimals: int) -> Any:
    """Convert and validate decree text according to its type and platform limits."""
    raw = text.strip()
    try:
        if spec.kind is RuleKind.BOOL:
            low = raw.lower()
            if low in _TRUE or low == tr("yes"):
                return True
            if low in _FALSE or low == tr("no"):
                return False
            raise InvalidInput(tr("Use yes/no."))
        if spec.kind is RuleKind.INT:
            value: Any = int(raw)
        elif spec.kind is RuleKind.MONEY:
            value = to_minor(raw, decimals)
        elif spec.kind is RuleKind.PCT:
            value = Decimal(raw[:-1]) / 100 if raw.endswith("%") else Decimal(raw)
            if not value.is_finite():
                raise InvalidInput(tr("Non-finite value."))
        elif spec.kind is RuleKind.IDLIST:
            if raw.lower() in ("", "none", "[]", tr("none")):
                return []
            value = sorted(
                {int(p) for p in raw.replace(";", ",").split(",") if p.strip()}
            )
            if len(value) > 50:
                raise InvalidInput(tr("Maximum 50 items."))
            return value
        else:  # pragma: no cover
            raise InvalidInput(tr("Unknown decree type."))
    except (ValueError, InvalidOperation):
        raise InvalidInput(tr("Invalid value for `{key}`.", key=spec.key)) from None
    if (spec.min is not None and value < spec.min) or (
        spec.max is not None and value > spec.max
    ):
        shown = (
            (lambda v: str(v))
            if spec.kind is not RuleKind.PCT
            else (lambda v: f"{Decimal(v) * 100:g}%")
        )
        raise InvalidInput(
            tr(
                "`{key}` must be between {min} and {max} (platform limit).",
                key=spec.key,
                min=shown(spec.min),
                max=shown(spec.max),
            )
        )
    return str(value) if spec.kind is RuleKind.PCT else value


def describe(spec: RuleSpec, value: Any, fmt: Callable[[int], str]) -> str:
    if spec.kind is RuleKind.MONEY:
        return fmt(int(value))
    if spec.kind is RuleKind.PCT:
        return f"{float(Decimal(str(value)) * 100):g}%"
    if spec.kind is RuleKind.BOOL:
        return tr("yes") if value else tr("no")
    if spec.kind is RuleKind.IDLIST:
        return ", ".join(map(str, value)) or tr("none")
    return str(value)


def effective_requirements(
    shifts_required: int, hours_per_shift: int, wage: int, rules: Rules
) -> tuple[int, int]:
    """Apply current labor rules to an existing contract.

    Returns ``(shifts_required, effective_wage)``. If a decree lowers shift or hour limits, required shifts
    are reduced when necessary (to a minimum of 1); if the hourly minimum wage increases,
    the effective wage is raised accordingly.
    """
    by_hours = max(1, rules["labor.max_hours_per_cycle"] // max(hours_per_shift, 1))
    required = max(
        1, min(shifts_required, rules["labor.max_shifts_per_cycle"], by_hours)
    )
    floor = rules["labor.min_wage_per_hour"] * hours_per_shift * required
    return required, max(wage, floor)

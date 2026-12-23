"""
PikiBot Noncommercial License 1.1.0

(c) Copyright 2026-present, DA-344
"""

# ``msgspec`` schemas for all JSON stored in the database or received from users.
# msgspec validates types, ranges, unknown fields, and tagged unions; there is no custom parser.
# Context-dependent semantic validation (for example, whether a variable exists in a scope or supports an operator)
# is handled by policy_engine.

from __future__ import annotations

import itertools
from decimal import Decimal
from typing import Annotated, Any, Literal, Union

from msgspec import Meta, Struct, field

from .enums import ChargeBearer, PolicyEffect

__all__ = (
    "Bracket",
    "BuyerConcentration",
    "ChargeRecord",
    "CircularTrade",
    "Condition",
    "DecreeProposal",
    "Effect",
    "Exempt",
    "FraudDetail",
    "Limit",
    "OpMeta",
    "Outcome",
    "PolicyDefinition",
    "PolicyToggleProposal",
    "Prohibit",
    "ProposalPayload",
    "RuleValue",
    "Snapshot",
    "Subsidy",
    "Tariff",
    "Tax",
)

Money = Annotated[int, Meta(ge=0)]
Tag = Annotated[str, Meta(pattern=r"^[a-z0-9_\-]{1,32}$")]
Label = Annotated[str, Meta(min_length=1, max_length=64)]
Message = Annotated[str, Meta(max_length=200)]

# Decree values: bool | integer (shifts, hours, or minor currency units) | percentage as text | list of IDs
RuleValue = Union[bool, int, str, list[int]]


# --------------------------------------------------------------------------- policies


class Condition(Struct, forbid_unknown_fields=True, omit_defaults=True):
    """Condition node: ``all`` | ``any`` | ``not`` | leaf (``var`` + ``op`` + ``value``)."""

    all: list[Condition] | None = None
    any: list[Condition] | None = None
    not_: Condition | None = field(default=None, name="not")
    var: str | None = None
    op: str | None = None
    value: Any = None

    def __post_init__(self) -> None:
        group = [x for x in (self.all, self.any, self.not_) if x is not None]
        leaf = self.var is not None or self.op is not None or self.value is not None
        if len(group) + (1 if leaf else 0) != 1:
            raise ValueError(
                "a node must contain exactly one of: all, any, not, or (var + op + value)"
            )
        if leaf and (self.var is None or self.op is None or self.value is None):
            raise ValueError("a leaf condition requires var, op, and value")
        for lst in (self.all, self.any):
            if lst is not None and not lst:
                raise ValueError("all/any require a non-empty list")


def _check_rate(rate: Decimal) -> None:
    if not rate.is_finite() or not 0 <= rate <= 1:
        raise ValueError("rate must be between 0 and 1")


class Bracket(Struct, forbid_unknown_fields=True):
    """Bracket in a progressive tax. ``up_to=None`` marks the final, unlimited bracket."""

    up_to: Decimal | None
    rate: Decimal

    def __post_init__(self) -> None:
        _check_rate(self.rate)


class _Amount(Struct, forbid_unknown_fields=True, omit_defaults=True, kw_only=True):
    """Amount rule: exactly one of ``rate`` | ``fixed`` | ``brackets``."""

    rate: Decimal | None = None
    fixed: Money | None = None
    brackets: Annotated[list[Bracket], Meta(min_length=1, max_length=10)] | None = None
    bracket_mode: Literal["marginal", "flat"] | None = None
    base: str | None = None
    tag: Tag | None = None
    label: Label | None = None

    def __post_init__(self) -> None:
        modes = [m for m in (self.rate, self.fixed, self.brackets) if m is not None]
        if len(modes) != 1:
            raise ValueError("specify exactly one of rate, fixed, or brackets")
        if self.rate is not None:
            _check_rate(self.rate)
        if self.brackets is not None:
            if self.bracket_mode is None:
                raise ValueError(
                    "bracket_mode is required: marginal (apply the rate to each bracket) or flat (apply it to the full amount)"
                )
            limits = [b.up_to for b in self.brackets]
            if limits[-1] is not None or any(x is None for x in limits[:-1]):
                raise ValueError(
                    "only the final bracket may have a null up_to, and it must be null"
                )
            finite = [x for x in limits[:-1] if x is not None]
            if any(x <= 0 for x in finite) or any(
                a >= b for a, b in itertools.pairwise(finite)
            ):
                raise ValueError("up_to must be greater than 0 and strictly increasing")
        elif self.bracket_mode is not None:
            raise ValueError("bracket_mode only applies when using brackets")


class Tax(_Amount, tag_field="type", tag="tax"):
    borne_by: Literal["payee", "payer"] | None = None


class Tariff(_Amount, tag_field="type", tag="tariff"):
    pass


class Subsidy(_Amount, tag_field="type", tag="subsidy"):
    pass


class Prohibit(
    Struct,
    tag_field="type",
    tag="prohibit",
    forbid_unknown_fields=True,
    omit_defaults=True,
):
    message: Message | None = None


class Limit(
    Struct,
    tag_field="type",
    tag="limit",
    forbid_unknown_fields=True,
    omit_defaults=True,
):
    var: str
    max: Decimal | None = None
    min: Decimal | None = None
    message: Message | None = None

    def __post_init__(self) -> None:
        if (self.max is None) == (self.min is None):
            raise ValueError("specify exactly one of max or min")


class Exempt(Struct, tag_field="type", tag="exempt", forbid_unknown_fields=True):
    tags: Annotated[list[Tag], Meta(min_length=1, max_length=16)]


Effect = Union[Tax, Tariff, Subsidy, Prohibit, Limit, Exempt]


class PolicyDefinition(Struct, forbid_unknown_fields=True, omit_defaults=True):
    effects: Annotated[list[Effect], Meta(min_length=1, max_length=16)]
    when: Condition | None = None
    description: Annotated[str, Meta(max_length=200)] | None = None


# --------------------------------------------------------------------------- other database JSON


class OpMeta(Struct, omit_defaults=True):
    reason: str | None = None


class ChargeRecord(Struct):
    kind: PolicyEffect
    amount: int
    borne_by: ChargeBearer
    label: str
    tag: str | None = None


class Outcome(Struct):
    """Result of applying a policy to an operation (audit record)."""

    allowed: bool
    denials: list[str]
    exempted: list[str]
    charges: list[ChargeRecord]


class Snapshot(Struct):
    """Simulated indicators for a country in a closed cycle."""

    cycle: int
    price_index: float
    inflation_pct: float
    purchasing_power: float
    gdp: int
    gdp_growth_pct: float
    population: int
    employed: int
    unemployment_pct: float
    productivity: int
    diversity: int
    supply: int
    treasury: int
    debt: int
    tax_revenue: int
    domestic_volume: int
    exports: int
    imports: int


class CircularTrade(Struct, tag_field="kind", tag="circular_trade"):
    accounts: list[int]
    good_id: int


class BuyerConcentration(Struct, tag_field="kind", tag="buyer_concentration"):
    buyer: int
    seller: int
    trades: int


FraudDetail = Union[CircularTrade, BuyerConcentration]


class DecreeProposal(Struct, tag_field="kind", tag="decree"):
    key: str
    text: str
    value: RuleValue


class PolicyToggleProposal(Struct, tag_field="kind", tag="policy_toggle"):
    policy_id: int
    active: bool


ProposalPayload = Union[DecreeProposal, PolicyToggleProposal]

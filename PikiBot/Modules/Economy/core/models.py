"""
PikiBot Noncommercial License 1.1.0

(c) Copyright 2026-present, DA-344
"""

from __future__ import annotations

from datetime import UTC, datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    Numeric,
    String,
    UniqueConstraint,
    event,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column

from PikiBot.API import database_model

from . import schemas as sc
from .enums import (
    CompanyType,
    ElectionStatus,
    GovernmentType,
    LoanStatus,
    OfferStatus,
    ProjectStatus,
    ProposalStatus,
)
from .errors import EconomyError
from .types import ID, MsgspecJSON

# all server-owned data belongs to ``eco_country`` (one server = one country), directly or through
# its company, citizen, or account. remaining Discord IDs (``*_discord_id``, ``author_id``, ``actor_id``) are
# audit data only: administrators may act without being citizens, and these IDs are not foreign keys.


def _now() -> datetime:
    return datetime.now(UTC)


def _pk() -> Mapped[int]:
    return mapped_column(ID, primary_key=True, autoincrement=True)


def _ts() -> Mapped[datetime]:
    return mapped_column(DateTime(timezone=True), default=_now)


def _fk(table: str, *, null: bool = False, index: bool = True, **kw: Any) -> Any:
    return mapped_column(ForeignKey(f"{table}.id", **kw), nullable=null, index=index)


# =========================================================================== catalog (editable in the database)


@database_model(table_name="eco_sector")
class Sector:
    id: Mapped[int] = _pk()
    key: Mapped[str] = mapped_column(String(24), unique=True)
    name: Mapped[str] = mapped_column(String(48))
    cost_points: Mapped[int] = mapped_column(Integer, default=0)
    starter: Mapped[bool] = mapped_column(Boolean, default=False)


@database_model(table_name="eco_sector_requirement")
class SectorRequirement:
    id: Mapped[int] = _pk()
    sector_id: Mapped[int] = _fk("eco_sector")
    requires_id: Mapped[int] = _fk("eco_sector")
    __table_args__ = (
        UniqueConstraint("sector_id", "requires_id"),
        CheckConstraint("sector_id <> requires_id"),
    )


@database_model(table_name="eco_good_category")
class GoodCategory:
    id: Mapped[int] = _pk()
    key: Mapped[str] = mapped_column(String(24), unique=True)
    name: Mapped[str] = mapped_column(String(48))


@database_model(table_name="eco_good")
class Good:
    id: Mapped[int] = _pk()
    key: Mapped[str] = mapped_column(String(32), unique=True)
    name: Mapped[str] = mapped_column(String(48))
    category_id: Mapped[int] = _fk("eco_good_category")
    sector_id: Mapped[int] = _fk("eco_sector")
    ref_price: Mapped[Decimal] = mapped_column(
        Numeric(24, 6), default=Decimal(1)
    )  # Major currency units; used before sales are observed.
    basket_weight: Mapped[int] = mapped_column(
        Integer, default=0
    )  # Weight in the price-index basket (0 = excluded).
    __table_args__ = (CheckConstraint("ref_price > 0 AND basket_weight >= 0"),)


@database_model(table_name="eco_recipe")
class Recipe:
    id: Mapped[int] = _pk()
    key: Mapped[str] = mapped_column(String(32), unique=True)
    name: Mapped[str] = mapped_column(String(48))
    sector_id: Mapped[int] = _fk("eco_sector")


@database_model(table_name="eco_recipe_item")
class RecipeItem:
    id: Mapped[int] = _pk()
    recipe_id: Mapped[int] = _fk("eco_recipe")
    good_id: Mapped[int] = _fk("eco_good")
    quantity: Mapped[int] = mapped_column(Integer)
    role: Mapped[str] = mapped_column(String(6))  # input | output
    __table_args__ = (
        UniqueConstraint("recipe_id", "good_id", "role"),
        CheckConstraint("quantity > 0 AND role IN ('input','output')"),
    )


@database_model(table_name="eco_project_type")
class ProjectType:
    id: Mapped[int] = _pk()
    key: Mapped[str] = mapped_column(String(32), unique=True)
    name: Mapped[str] = mapped_column(String(48))
    cost_major: Mapped[int] = mapped_column(BigInteger)
    cost_points: Mapped[int] = mapped_column(Integer)
    duration_cycles: Mapped[int] = mapped_column(Integer)
    production_bonus: Mapped[int] = mapped_column(Integer, default=0)
    freight_discount: Mapped[int] = mapped_column(Integer, default=0)
    trade_enabled: Mapped[bool] = mapped_column(Boolean, default=False)


@database_model(table_name="eco_milestone_type")
class MilestoneType:
    id: Mapped[int] = _pk()
    key: Mapped[str] = mapped_column(
        String(32), unique=True
    )  # The metric checked by this milestone is identified by this key.
    name: Mapped[str] = mapped_column(String(80))
    points: Mapped[int] = mapped_column(Integer)
    threshold: Mapped[int] = mapped_column(Integer, default=1)


@database_model(table_name="eco_rule_def")
class RuleDef:
    """Decree definition (type, default value, and platform limits). Countries store only their chosen value."""

    id: Mapped[int] = _pk()
    key: Mapped[str] = mapped_column(String(48), unique=True)
    kind: Mapped[str] = mapped_column(String(8))  # int | bool | money | pct | idlist
    description: Mapped[str] = mapped_column(String(160))
    default_value: Mapped[sc.RuleValue] = mapped_column(MsgspecJSON(sc.RuleValue))
    min_value: Mapped[sc.RuleValue | None] = mapped_column(
        MsgspecJSON(sc.RuleValue), nullable=True
    )
    max_value: Mapped[sc.RuleValue | None] = mapped_column(
        MsgspecJSON(sc.RuleValue), nullable=True
    )


# =========================================================================== country, currency, citizens


@database_model(table_name="eco_country")
class Country:
    id: Mapped[int] = _pk()
    guild_id: Mapped[int] = mapped_column(BigInteger, unique=True)
    name: Mapped[str] = mapped_column(String(64), unique=True)
    government_type: Mapped[str] = mapped_column(
        String(16), default=GovernmentType.APPOINTED.value
    )  # appointed | elected
    # The representative is a citizen of this country (referential integrity; ``use_alter`` breaks the cycle with eco_citizen).
    representative_citizen_id: Mapped[int | None] = mapped_column(
        ForeignKey(
            "eco_citizen.id", use_alter=True, name="fk_eco_country_representative"
        ),
        nullable=True,
    )
    term_end_cycle: Mapped[int | None] = mapped_column(Integer, nullable=True)
    development_points: Mapped[int] = mapped_column(Integer, default=0)
    cycle_seconds: Mapped[int] = mapped_column(
        Integer, default=86_400
    )  # Fixed when the country is founded.
    cycle_epoch: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = _ts()
    __table_args__ = (
        CheckConstraint("development_points >= 0"),
        CheckConstraint("government_type IN ('appointed','elected')"),
    )


@database_model(table_name="eco_currency")
class Currency:
    id: Mapped[int] = _pk()
    country_id: Mapped[int] = mapped_column(ForeignKey("eco_country.id"), unique=True)
    code: Mapped[str] = mapped_column(String(8), unique=True)
    name: Mapped[str] = mapped_column(String(32))
    symbol: Mapped[str] = mapped_column(String(4))
    decimals: Mapped[int] = mapped_column(Integer, default=2)
    reference_rate: Mapped[Decimal] = mapped_column(Numeric(24, 12), default=Decimal(1))
    rate_updated_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    __table_args__ = (
        CheckConstraint("decimals BETWEEN 0 AND 4 AND reference_rate > 0"),
    )


@database_model(table_name="eco_citizen")
class Citizen:
    id: Mapped[int] = _pk()
    country_id: Mapped[int] = _fk("eco_country")
    discord_id: Mapped[int] = mapped_column(BigInteger, index=True)
    active: Mapped[bool] = mapped_column(Boolean, default=True)
    created_at: Mapped[datetime] = _ts()
    __table_args__ = (UniqueConstraint("country_id", "discord_id"),)


@database_model(table_name="eco_cycle_state")
class CycleState:
    """Most recently processed cycle for each country."""

    country_id: Mapped[int] = mapped_column(
        ForeignKey("eco_country.id"), primary_key=True, autoincrement=False
    )
    last_processed_cycle: Mapped[int] = mapped_column(Integer)


# =========================================================================== money


@database_model(table_name="eco_account")
class Account:
    """Account for a citizen, company, or system (treasury/bank/clearing house), with real foreign keys."""

    id: Mapped[int] = _pk()
    country_id: Mapped[int] = _fk("eco_country")
    currency_id: Mapped[int] = _fk("eco_currency")
    kind: Mapped[str] = mapped_column(
        String(10)
    )  # citizen | company | treasury | bank | clearing
    citizen_id: Mapped[int | None] = mapped_column(
        ForeignKey("eco_citizen.id"), nullable=True, unique=True
    )
    company_id: Mapped[int | None] = mapped_column(
        ForeignKey("eco_company.id", use_alter=True, name="fk_eco_account_company"),
        nullable=True,
        unique=True,
    )
    balance: Mapped[int] = mapped_column(BigInteger, default=0)
    allow_negative: Mapped[bool] = mapped_column(Boolean, default=False)
    __table_args__ = (
        CheckConstraint("balance >= 0 OR allow_negative"),
        CheckConstraint(
            "(kind = 'citizen' AND citizen_id IS NOT NULL AND company_id IS NULL) OR "
            "(kind = 'company' AND company_id IS NOT NULL AND citizen_id IS NULL) OR "
            "(kind IN ('treasury','bank','clearing') AND citizen_id IS NULL AND company_id IS NULL)"
        ),
        # One system account per type and currency (each currency belongs to exactly one country).
        Index(
            "uq_eco_account_system",
            "kind",
            "currency_id",
            unique=True,
            postgresql_where=text("kind IN ('treasury','bank','clearing')"),
            sqlite_where=text("kind IN ('treasury','bank','clearing')"),
        ),
    )


@database_model(table_name="eco_operation")
class Operation:
    """Groups the ledger entries for an economic operation. Immutable."""

    id: Mapped[int] = _pk()
    key: Mapped[str | None] = mapped_column(String(128), unique=True, nullable=True)
    kind: Mapped[str] = mapped_column(String(32))
    actor_id: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    meta: Mapped[sc.OpMeta | None] = mapped_column(
        MsgspecJSON(sc.OpMeta), nullable=True
    )
    created_at: Mapped[datetime] = _ts()


@database_model(table_name="eco_ledger_entry")
class LedgerEntry:
    """Ledger entry. Immutable: the ORM does not allow UPDATE or DELETE."""

    id: Mapped[int] = _pk()
    operation_id: Mapped[int] = _fk("eco_operation")
    kind: Mapped[str] = mapped_column(String(32), index=True)
    amount: Mapped[int] = mapped_column(BigInteger)
    currency_id: Mapped[int] = _fk("eco_currency")
    from_account_id: Mapped[int | None] = _fk("eco_account", null=True)
    to_account_id: Mapped[int | None] = _fk("eco_account", null=True)
    ref_type: Mapped[str | None] = mapped_column(
        String(24), nullable=True
    )  # Polymorphic reference (informational only).
    ref_id: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    memo: Mapped[str | None] = mapped_column(String(200), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=_now, index=True
    )
    __table_args__ = (CheckConstraint("amount > 0"),)


def _immutable(*_: Any) -> None:
    raise EconomyError("The ledger is immutable.")


for _model in (LedgerEntry, Operation):
    event.listen(_model, "before_update", _immutable)
    event.listen(_model, "before_delete", _immutable)


# =========================================================================== companies, bienes, market


@database_model(table_name="eco_company")
class Company:
    id: Mapped[int] = _pk()
    country_id: Mapped[int] = _fk("eco_country")
    name: Mapped[str] = mapped_column(String(40))
    sector_id: Mapped[int] = _fk("eco_sector")
    company_type: Mapped[str] = mapped_column(
        String(16), default=CompanyType.PRIVATE.value
    )
    owner_citizen_id: Mapped[int | None] = _fk("eco_citizen", null=True)
    active: Mapped[bool] = mapped_column(Boolean, default=True)
    created_at: Mapped[datetime] = _ts()
    __table_args__ = (
        UniqueConstraint("country_id", "name"),
        CheckConstraint("company_type IN ('private','public','cooperative')"),
    )


@database_model(table_name="eco_share")
class Share:
    """Ownership shares (1,000 total for private companies; 1 per partner in cooperatives)."""

    id: Mapped[int] = _pk()
    company_id: Mapped[int] = _fk("eco_company")
    citizen_id: Mapped[int] = _fk("eco_citizen")
    quantity: Mapped[int] = mapped_column(Integer)
    __table_args__ = (
        UniqueConstraint("company_id", "citizen_id"),
        CheckConstraint("quantity >= 0"),
    )


@database_model(table_name="eco_inventory")
class Inventory:
    """Inventory held by a citizen or company, valued at weighted average cost (``cost_total`` in minor units)."""

    id: Mapped[int] = _pk()
    citizen_id: Mapped[int | None] = _fk("eco_citizen", null=True)
    company_id: Mapped[int | None] = _fk("eco_company", null=True)
    good_id: Mapped[int] = _fk("eco_good")
    quantity: Mapped[int] = mapped_column(BigInteger, default=0)
    cost_total: Mapped[int] = mapped_column(BigInteger, default=0)
    __table_args__ = (
        UniqueConstraint("citizen_id", "good_id"),
        UniqueConstraint("company_id", "good_id"),
        CheckConstraint("quantity >= 0"),
        CheckConstraint("(citizen_id IS NULL) <> (company_id IS NULL)"),
    )


@database_model(table_name="eco_offer")
class Offer:
    id: Mapped[int] = _pk()
    country_id: Mapped[int] = _fk("eco_country")
    seller_citizen_id: Mapped[int | None] = _fk("eco_citizen", null=True)
    seller_company_id: Mapped[int | None] = _fk("eco_company", null=True)
    good_id: Mapped[int] = _fk("eco_good")
    quantity: Mapped[int] = mapped_column(BigInteger)
    cost_total: Mapped[int] = mapped_column(BigInteger, default=0)
    unit_price: Mapped[int] = mapped_column(BigInteger)
    international: Mapped[bool] = mapped_column(Boolean, default=False)
    status: Mapped[str] = mapped_column(
        String(12), default=OfferStatus.OPEN.value, index=True
    )
    created_at: Mapped[datetime] = _ts()
    __table_args__ = (
        CheckConstraint("quantity >= 0 AND unit_price > 0"),
        CheckConstraint("(seller_citizen_id IS NULL) <> (seller_company_id IS NULL)"),
        CheckConstraint("status IN ('open','closed','cancelled')"),
    )


@database_model(table_name="eco_job_offer")
class JobOffer:
    id: Mapped[int] = _pk()
    company_id: Mapped[int] = _fk("eco_company")
    title: Mapped[str] = mapped_column(String(48))
    wage: Mapped[int] = mapped_column(
        BigInteger
    )  # Per cycle, if required shifts are completed.
    shifts_per_cycle: Mapped[int] = mapped_column(Integer, default=1)
    hours_per_shift: Mapped[int] = mapped_column(Integer, default=4)
    slots: Mapped[int] = mapped_column(Integer, default=1)
    created_at: Mapped[datetime] = _ts()
    __table_args__ = (
        CheckConstraint(
            "wage > 0 AND slots >= 0 AND shifts_per_cycle >= 1 AND hours_per_shift >= 1"
        ),
    )


@database_model(table_name="eco_employment")
class Employment:
    id: Mapped[int] = _pk()
    company_id: Mapped[int] = _fk("eco_company")
    citizen_id: Mapped[int] = _fk("eco_citizen")
    wage: Mapped[int] = mapped_column(BigInteger)
    shifts_required: Mapped[int] = mapped_column(Integer, default=1)
    hours_per_shift: Mapped[int] = mapped_column(Integer, default=4)
    started_cycle: Mapped[int] = mapped_column(Integer)
    active: Mapped[bool] = mapped_column(Boolean, default=True)
    missed_payments: Mapped[int] = mapped_column(Integer, default=0)
    __table_args__ = (UniqueConstraint("company_id", "citizen_id"),)


@database_model(table_name="eco_shift")
class Shift:
    id: Mapped[int] = _pk()
    employment_id: Mapped[int] = _fk("eco_employment")
    cycle: Mapped[int] = mapped_column(Integer)
    seq: Mapped[int] = mapped_column(Integer)
    hours: Mapped[int] = mapped_column(Integer)
    created_at: Mapped[datetime] = _ts()
    __table_args__ = (UniqueConstraint("employment_id", "cycle", "seq"),)


@database_model(table_name="eco_work_cooldown")
class WorkCooldown:
    """Last completed work shift and its real-time cooldown, scoped to one citizen and country/server."""

    country_id: Mapped[int] = mapped_column(
        ForeignKey("eco_country.id", ondelete="CASCADE"), primary_key=True
    )
    citizen_id: Mapped[int] = mapped_column(
        ForeignKey("eco_citizen.id", ondelete="CASCADE"), primary_key=True
    )
    last_worked_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    cooldown_seconds: Mapped[int] = mapped_column(Integer)
    __table_args__ = (CheckConstraint("cooldown_seconds >= 0"),)


@database_model(table_name="eco_production_run")
class ProductionRun:
    id: Mapped[int] = _pk()
    company_id: Mapped[int] = _fk("eco_company")
    recipe_id: Mapped[int] = _fk("eco_recipe")
    cycle: Mapped[int] = mapped_column(Integer, index=True)
    runs: Mapped[int] = mapped_column(Integer)
    created_at: Mapped[datetime] = _ts()


@database_model(table_name="eco_cogs")
class CogsEntry:
    """Cost of goods sold (inventory weighted average cost) per company and cycle."""

    id: Mapped[int] = _pk()
    company_id: Mapped[int] = _fk("eco_company")
    cycle: Mapped[int] = mapped_column(Integer, index=True)
    amount: Mapped[int] = mapped_column(BigInteger)


@database_model(table_name="eco_company_period")
class CompanyPeriod:
    """Accounting snapshot per cycle; its uniqueness prevents processing the same period twice."""

    id: Mapped[int] = _pk()
    company_id: Mapped[int] = _fk("eco_company")
    cycle: Mapped[int] = mapped_column(Integer)
    gross_income: Mapped[int] = mapped_column(BigInteger)
    costs: Mapped[int] = mapped_column(BigInteger)
    profit: Mapped[int] = mapped_column(BigInteger)
    __table_args__ = (UniqueConstraint("company_id", "cycle"),)


@database_model(table_name="eco_trade_log")
class TradeLog:
    """Each purchase or sale of goods (basis for price indices, GDP, and fraud detection)."""

    id: Mapped[int] = _pk()
    country_id: Mapped[int] = _fk("eco_country")
    cycle: Mapped[int] = mapped_column(Integer, index=True)
    good_id: Mapped[int] = _fk("eco_good")
    quantity: Mapped[int] = mapped_column(BigInteger)
    unit_price: Mapped[int] = mapped_column(BigInteger)
    value: Mapped[int] = mapped_column(BigInteger)
    scope: Mapped[str] = mapped_column(String(10))  # domestic | export | import
    buyer_account_id: Mapped[int | None] = _fk("eco_account", null=True)
    seller_account_id: Mapped[int | None] = _fk("eco_account", null=True)
    created_at: Mapped[datetime] = _ts()
    __table_args__ = (CheckConstraint("scope IN ('domestic','export','import')"),)


@database_model(table_name="eco_stat_snapshot")
class StatSnapshot:
    id: Mapped[int] = _pk()
    country_id: Mapped[int] = _fk("eco_country")
    cycle: Mapped[int] = mapped_column(Integer)
    data: Mapped[sc.Snapshot] = mapped_column(MsgspecJSON(sc.Snapshot))
    __table_args__ = (UniqueConstraint("country_id", "cycle"),)


@database_model(table_name="eco_fraud_flag")
class FraudFlag:
    """Potential abuse flag for human review; it never triggers an automatic penalty."""

    id: Mapped[int] = _pk()
    country_id: Mapped[int] = _fk("eco_country")
    cycle: Mapped[int] = mapped_column(Integer)
    kind: Mapped[str] = mapped_column(String(24))
    detail: Mapped[sc.FraudDetail] = mapped_column(MsgspecJSON(sc.FraudDetail))
    reviewed: Mapped[bool] = mapped_column(Boolean, default=False)
    created_at: Mapped[datetime] = _ts()


# =========================================================================== economic policy


@database_model(table_name="eco_policy")
class Policy:
    id: Mapped[int] = _pk()
    country_id: Mapped[int] = _fk("eco_country")
    name: Mapped[str] = mapped_column(String(48))
    scope: Mapped[str] = mapped_column(String(24), index=True)
    priority: Mapped[int] = mapped_column(Integer, default=0)
    active: Mapped[bool] = mapped_column(Boolean, default=True)
    version: Mapped[int] = mapped_column(Integer, default=1)
    definition: Mapped[sc.PolicyDefinition] = mapped_column(
        MsgspecJSON(sc.PolicyDefinition)
    )
    author_id: Mapped[int] = mapped_column(BigInteger)
    valid_from_cycle: Mapped[int | None] = mapped_column(Integer, nullable=True)
    valid_until_cycle: Mapped[int | None] = mapped_column(Integer, nullable=True)
    created_at: Mapped[datetime] = _ts()
    __table_args__ = (UniqueConstraint("country_id", "name"),)


@database_model(table_name="eco_policy_version")
class PolicyVersion:
    id: Mapped[int] = _pk()
    policy_id: Mapped[int] = _fk("eco_policy")
    version: Mapped[int] = mapped_column(Integer)
    definition: Mapped[sc.PolicyDefinition] = mapped_column(
        MsgspecJSON(sc.PolicyDefinition)
    )
    priority: Mapped[int] = mapped_column(Integer)
    author_id: Mapped[int] = mapped_column(BigInteger)
    note: Mapped[str | None] = mapped_column(String(100), nullable=True)
    created_at: Mapped[datetime] = _ts()
    __table_args__ = (UniqueConstraint("policy_id", "version"),)


@database_model(table_name="eco_policy_application")
class PolicyApplication:
    """Audit record of which policy (and version) was applied to an operation and with what result."""

    id: Mapped[int] = _pk()
    operation_id: Mapped[int | None] = _fk("eco_operation", null=True)
    policy_id: Mapped[int] = _fk("eco_policy")
    policy_version: Mapped[int] = mapped_column(Integer)
    scope: Mapped[str] = mapped_column(String(24))
    outcome: Mapped[sc.Outcome] = mapped_column(MsgspecJSON(sc.Outcome))
    created_at: Mapped[datetime] = _ts()


@database_model(table_name="eco_rule")
class Rule:
    """Decreed value for a country's decree definition."""

    id: Mapped[int] = _pk()
    country_id: Mapped[int] = _fk("eco_country")
    rule_def_id: Mapped[int] = _fk("eco_rule_def")
    value: Mapped[sc.RuleValue] = mapped_column(MsgspecJSON(sc.RuleValue))
    __table_args__ = (UniqueConstraint("country_id", "rule_def_id"),)


@database_model(table_name="eco_rule_change")
class RuleChange:
    id: Mapped[int] = _pk()
    country_id: Mapped[int] = _fk("eco_country")
    rule_def_id: Mapped[int] = _fk("eco_rule_def")
    old: Mapped[sc.RuleValue | None] = mapped_column(
        MsgspecJSON(sc.RuleValue), nullable=True
    )
    new: Mapped[sc.RuleValue | None] = mapped_column(
        MsgspecJSON(sc.RuleValue), nullable=True
    )
    author_id: Mapped[int] = mapped_column(BigInteger)
    via: Mapped[str] = mapped_column(
        String(16), default="decree"
    )  # decree | referendum
    cycle: Mapped[int] = mapped_column(Integer)
    created_at: Mapped[datetime] = _ts()


# =========================================================================== policy: elections and referendums


@database_model(table_name="eco_election")
class Election:
    id: Mapped[int] = _pk()
    country_id: Mapped[int] = _fk("eco_country")
    status: Mapped[str] = mapped_column(
        String(10), default=ElectionStatus.OPEN.value, index=True
    )
    start_cycle: Mapped[int] = mapped_column(Integer)
    ends_cycle: Mapped[int] = mapped_column(Integer)
    winner_citizen_id: Mapped[int | None] = _fk("eco_citizen", null=True)


@database_model(table_name="eco_candidate")
class Candidate:
    id: Mapped[int] = _pk()
    election_id: Mapped[int] = _fk("eco_election")
    citizen_id: Mapped[int] = _fk("eco_citizen")
    __table_args__ = (UniqueConstraint("election_id", "citizen_id"),)


@database_model(table_name="eco_ballot")
class Ballot:
    id: Mapped[int] = _pk()
    election_id: Mapped[int] = _fk("eco_election")
    voter_citizen_id: Mapped[int] = _fk("eco_citizen")
    candidate_id: Mapped[int] = _fk("eco_candidate")
    __table_args__ = (UniqueConstraint("election_id", "voter_citizen_id"),)


@database_model(table_name="eco_proposal")
class Proposal:
    """Citizen vote on a decree or policy activation."""

    id: Mapped[int] = _pk()
    country_id: Mapped[int] = _fk("eco_country")
    kind: Mapped[str] = mapped_column(String(16))  # decree | policy_toggle
    payload: Mapped[sc.ProposalPayload] = mapped_column(MsgspecJSON(sc.ProposalPayload))
    title: Mapped[str] = mapped_column(String(80))
    proposer_discord_id: Mapped[int] = mapped_column(BigInteger)
    ends_cycle: Mapped[int] = mapped_column(Integer)
    status: Mapped[str] = mapped_column(
        String(10), default=ProposalStatus.OPEN.value, index=True
    )  # open|passed|rejected|void


@database_model(table_name="eco_proposal_vote")
class ProposalVote:
    id: Mapped[int] = _pk()
    proposal_id: Mapped[int] = _fk("eco_proposal")
    citizen_id: Mapped[int] = _fk("eco_citizen")
    approve: Mapped[bool] = mapped_column(Boolean)
    __table_args__ = (UniqueConstraint("proposal_id", "citizen_id"),)


# =========================================================================== desarrollo domestic


@database_model(table_name="eco_sector_unlock")
class SectorUnlock:
    id: Mapped[int] = _pk()
    country_id: Mapped[int] = _fk("eco_country")
    sector_id: Mapped[int] = _fk("eco_sector")
    created_at: Mapped[datetime] = _ts()
    __table_args__ = (UniqueConstraint("country_id", "sector_id"),)


@database_model(table_name="eco_license")
class License:
    id: Mapped[int] = _pk()
    country_id: Mapped[int] = _fk("eco_country")
    company_id: Mapped[int] = _fk("eco_company")
    sector_id: Mapped[int] = _fk("eco_sector")
    granted_by: Mapped[int] = mapped_column(BigInteger)
    expires_cycle: Mapped[int | None] = mapped_column(Integer, nullable=True)
    __table_args__ = (UniqueConstraint("company_id", "sector_id"),)


@database_model(table_name="eco_milestone_claim")
class MilestoneClaim:
    id: Mapped[int] = _pk()
    country_id: Mapped[int] = _fk("eco_country")
    milestone_id: Mapped[int] = _fk("eco_milestone_type")
    points: Mapped[int] = mapped_column(Integer)
    cycle: Mapped[int] = mapped_column(Integer)
    __table_args__ = (UniqueConstraint("country_id", "milestone_id"),)


@database_model(table_name="eco_project")
class Project:
    id: Mapped[int] = _pk()
    country_id: Mapped[int] = _fk("eco_country")
    project_type_id: Mapped[int] = _fk("eco_project_type")
    status: Mapped[str] = mapped_column(
        String(12), default=ProjectStatus.BUILDING.value
    )
    started_cycle: Mapped[int] = mapped_column(Integer)
    finish_cycle: Mapped[int] = mapped_column(Integer)
    __table_args__ = (UniqueConstraint("country_id", "project_type_id"),)


@database_model(table_name="eco_loan")
class Loan:
    id: Mapped[int] = _pk()
    country_id: Mapped[int] = _fk("eco_country")
    currency_id: Mapped[int] = _fk("eco_currency")
    principal: Mapped[int] = mapped_column(BigInteger)
    outstanding: Mapped[int] = mapped_column(BigInteger)
    rate: Mapped[Decimal] = mapped_column(
        Numeric(10, 6)
    )  # Interest per cycle on the outstanding principal.
    installments: Mapped[int] = mapped_column(Integer)
    paid_installments: Mapped[int] = mapped_column(Integer, default=0)
    missed: Mapped[int] = mapped_column(Integer, default=0)
    total_missed: Mapped[int] = mapped_column(Integer, default=0)
    restructured: Mapped[int] = mapped_column(Integer, default=0)
    interest_paid: Mapped[int] = mapped_column(BigInteger, default=0)
    status: Mapped[str] = mapped_column(
        String(12), default=LoanStatus.ACTIVE.value, index=True
    )
    created_cycle: Mapped[int] = mapped_column(Integer)
    next_due_cycle: Mapped[int] = mapped_column(Integer)
    __table_args__ = (CheckConstraint("status IN ('active','repaid','defaulted')"),)


Index("ix_eco_entry_kind_time", LedgerEntry.kind, LedgerEntry.created_at)

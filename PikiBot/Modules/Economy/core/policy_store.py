"""
PikiBot Noncommercial License 1.1.0

(c) Copyright 2026-present, DA-344
"""

from __future__ import annotations

from typing import Any

import msgspec
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from . import schemas as sc
from .enums import PolicyScope
from .errors import InvalidInput, NotFound, PolicyValidationError
from .i18n import N_, tr
from .models import Policy, PolicyApplication, PolicyVersion
from .policy_engine import (
    Evaluation,
    PolicyDef,
    coerce_definition,
    parse_definition,
    validate_definition,
)
from .settings import EconomySettings

__all__ = (
    "TEMPLATES",
    "create_policy",
    "edit_policy",
    "list_policies",
    "load_active",
    "log_application",
    "rollback_policy",
    "set_active",
)

MAX_DEFINITION_BYTES = 8_192


def _to_def(p: Policy) -> PolicyDef:
    return PolicyDef(
        p.id,
        p.name,
        PolicyScope(p.scope),
        p.priority,
        p.version,
        p.definition,
        p.active,
        p.valid_from_cycle,
        p.valid_until_cycle,
    )


async def load_active(
    session: AsyncSession, country_id: int, scope: PolicyScope | str
) -> list[PolicyDef]:
    scope = PolicyScope(scope)
    rows = await session.execute(
        select(Policy).where(
            Policy.country_id == country_id,
            Policy.scope == scope.value,
            Policy.active.is_(True),
        )
    )
    return [_to_def(p) for p in rows.scalars()]


async def list_policies(
    session: AsyncSession, country_id: int
) -> list[tuple[int, str, str, int, int, bool]]:
    rows = await session.execute(
        select(
            Policy.id,
            Policy.name,
            Policy.scope,
            Policy.priority,
            Policy.version,
            Policy.active,
        )
        .where(Policy.country_id == country_id)
        .order_by(Policy.scope, Policy.id)
    )
    return [tuple(r) for r in rows]


def _check(scope: str, definition: Any) -> sc.PolicyDefinition:
    """Validate with msgspec (format) and semantically (scope). Accept JSON text, a dict, or ``PolicyDefinition``."""
    parsed = (
        parse_definition(definition)
        if isinstance(definition, (str, bytes))
        else coerce_definition(definition)
    )
    errors = validate_definition(scope, parsed)
    if errors:
        raise PolicyValidationError(errors)
    if len(msgspec.json.encode(parsed)) > MAX_DEFINITION_BYTES:
        raise PolicyValidationError(
            [tr("The definition exceeds {limit} bytes", limit=MAX_DEFINITION_BYTES)]
        )
    return parsed


async def _get(session: AsyncSession, country_id: int, policy_id: int) -> Policy:
    p = (
        await session.execute(
            select(Policy).where(
                Policy.id == policy_id, Policy.country_id == country_id
            )
        )
    ).scalar_one_or_none()
    if p is None:
        raise NotFound(tr("Policy #{id} does not exist in this country.", id=policy_id))
    return p


async def create_policy(
    session: AsyncSession,
    settings: EconomySettings,
    country_id: int,
    *,
    name: str,
    scope: PolicyScope | str,
    priority: int,
    definition: Any,
    author_id: int,
    valid_from_cycle: int | None = None,
    valid_until_cycle: int | None = None,
) -> int:
    if not 3 <= len(name) <= 48:
        raise InvalidInput(tr("Policy names must be between 3 and 48 characters long."))
    if not -1000 <= priority <= 1000:
        raise InvalidInput(tr("Priority must be between -1000 and 1000."))
    scope = PolicyScope(scope)
    definition = _check(scope.value, definition)
    active = (
        await session.execute(
            select(func.count())
            .select_from(Policy)
            .where(Policy.country_id == country_id, Policy.active.is_(True))
        )
    ).scalar_one()
    if active >= settings.max_active_policies:
        raise InvalidInput(
            tr(
                "Maximum of {limit} active policies reached.",
                limit=settings.max_active_policies,
            )
        )
    clash = (
        await session.execute(
            select(Policy.id).where(
                Policy.country_id == country_id, Policy.name == name
            )
        )
    ).scalar_one_or_none()
    if clash is not None:
        raise InvalidInput(
            tr("A policy named “{name}” already exists (#{id}).", name=name, id=clash)
        )
    p = Policy(
        country_id=country_id,
        name=name,
        scope=scope.value,
        priority=priority,
        definition=definition,
        author_id=author_id,
        valid_from_cycle=valid_from_cycle,
        valid_until_cycle=valid_until_cycle,
    )
    session.add(p)
    await session.flush()
    session.add(
        PolicyVersion(
            policy_id=p.id,
            version=1,
            definition=definition,
            priority=priority,
            author_id=author_id,
            note="creation",
        )
    )
    return p.id


async def edit_policy(
    session: AsyncSession,
    country_id: int,
    policy_id: int,
    *,
    definition: Any,
    author_id: int,
    priority: int | None = None,
    note: str | None = None,
) -> int:
    p = await _get(session, country_id, policy_id)
    definition = _check(p.scope, definition)
    p.version += 1
    p.definition = definition
    if priority is not None:
        p.priority = priority
    session.add(
        PolicyVersion(
            policy_id=p.id,
            version=p.version,
            definition=definition,
            priority=p.priority,
            author_id=author_id,
            note=note,
        )
    )
    await session.flush()
    return p.version


async def set_active(
    session: AsyncSession, country_id: int, policy_id: int, active: bool
) -> None:
    (await _get(session, country_id, policy_id)).active = active


async def rollback_policy(
    session: AsyncSession, country_id: int, policy_id: int, version: int, author_id: int
) -> int:
    """Restore an earlier version as a new version; the history is never rewritten."""
    p = await _get(session, country_id, policy_id)
    old = (
        await session.execute(
            select(PolicyVersion).where(
                PolicyVersion.policy_id == p.id, PolicyVersion.version == version
            )
        )
    ).scalar_one_or_none()
    if old is None:
        raise NotFound(
            tr("Policy #{id} has no version {version}.", id=policy_id, version=version)
        )
    return await edit_policy(
        session,
        country_id,
        policy_id,
        definition=old.definition,
        author_id=author_id,
        priority=old.priority,
        note=f"reverted to v{version}",
    )


async def log_application(
    session: AsyncSession,
    operation_id: int | None,
    scope: PolicyScope | str,
    ev: Evaluation,
) -> None:
    scope = PolicyScope(scope).value
    for a in ev.applied:
        if a.matched:
            session.add(
                PolicyApplication(
                    operation_id=operation_id,
                    policy_id=a.policy_id,
                    policy_version=a.version,
                    scope=scope,
                    outcome=ev.to_outcome(a.policy_id),
                )
            )


def _m(major: int, decimals: int) -> int:
    return major * 10**decimals


TEMPLATES: dict[str, tuple[PolicyScope, int, str]] = {
    "vat": (
        PolicyScope.TRANSACTION,
        0,
        N_("5% VAT on sales, paid by the buyer (tag `vat`)"),
    ),
    "food_exempt": (
        PolicyScope.TRANSACTION,
        10,
        N_("Exempt food and agricultural products from VAT"),
    ),
    "corporate_tax": (
        PolicyScope.COMPANY_PERIOD,
        0,
        N_("Progressive corporate tax (10/20/30%)"),
    ),
    "mining_license": (
        PolicyScope.ACTIVITY,
        0,
        N_("Require a license to produce in the mining sector"),
    ),
    "import_tariff": (PolicyScope.IMPORT, 0, N_("General 10% tariff on imports")),
    "farm_subsidy": (
        PolicyScope.TRANSACTION,
        0,
        N_("3% subsidy for sales of agricultural goods"),
    ),
    "min_wage": (
        PolicyScope.LABOR,
        0,
        N_("Minimum wage of 5 major currency units per cycle"),
    ),
}


def build_template(name: str, decimals: int) -> tuple[PolicyScope, int, dict[str, Any]]:
    """Return (scope, priority, definition) for a template, with amounts in major currency units."""
    if name not in TEMPLATES:
        raise NotFound(
            tr(
                "Unknown template. Available templates: {templates}",
                templates=", ".join(TEMPLATES),
            )
        )
    scope, prio, _ = TEMPLATES[name]
    d: dict[str, Any]
    if name == "vat":
        d = {
            "effects": [
                {
                    "type": "tax",
                    "rate": "0.05",
                    "borne_by": "payer",
                    "tag": "vat",
                    "label": "VAT",
                }
            ]
        }
    elif name == "food_exempt":
        d = {
            "when": {
                "var": "good.category",
                "op": "in",
                "value": ["food", "agricultural"],
            },
            "effects": [{"type": "exempt", "tags": ["vat"]}],
        }
    elif name == "corporate_tax":
        d = {
            "effects": [
                {
                    "type": "tax",
                    "label": tr("Corporate tax"),
                    "bracket_mode": "marginal",
                    "brackets": [
                        {"up_to": _m(1_000, decimals), "rate": "0.10"},
                        {"up_to": _m(10_000, decimals), "rate": "0.20"},
                        {"up_to": None, "rate": "0.30"},
                    ],
                }
            ]
        }
    elif name == "mining_license":
        d = {
            "when": {
                "all": [
                    {"var": "activity", "op": "eq", "value": "production"},
                    {"var": "company.sector", "op": "eq", "value": "mining"},
                    {"var": "company.has_license", "op": "eq", "value": False},
                ]
            },
            "effects": [
                {
                    "type": "prohibit",
                    "message": tr("Mining requires a government license."),
                }
            ],
        }
    elif name == "import_tariff":
        d = {"effects": [{"type": "tariff", "rate": "0.10", "label": tr("Tariff")}]}
    elif name == "farm_subsidy":
        d = {
            "when": {"var": "good.sector", "op": "eq", "value": "agriculture"},
            "effects": [
                {"type": "subsidy", "rate": "0.03", "label": tr("Agricultural subsidy")}
            ],
        }
    else:
        d = {
            "effects": [
                {
                    "type": "limit",
                    "var": "wage",
                    "min": _m(5, decimals),
                    "message": tr("Wage is below the minimum."),
                }
            ]
        }
    return scope, prio, d

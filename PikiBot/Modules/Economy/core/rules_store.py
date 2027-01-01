"""
PikiBot Noncommercial License 1.1.0

(c) Copyright 2026-present, DA-344
"""

from __future__ import annotations

from decimal import Decimal
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from .dbutil import insert_unique
from .errors import NotFound
from .i18n import tr
from .models import Rule, RuleChange, RuleDef
from .rules import MAX_WORK_HOURS_PER_DAY, RULES, RuleKind, Rules, RuleSpec

__all__ = ("load_rules", "reset_rule", "seed_rules", "set_rule")


def _bound(kind: RuleKind | str, value: Any) -> Any:
    return (
        Decimal(str(value))
        if RuleKind(kind) is RuleKind.PCT and value is not None
        else value
    )


async def seed_rules(session: AsyncSession) -> None:
    """Insert missing decree definitions without overwriting database edits."""
    have = set((await session.execute(select(RuleDef.key))).scalars())
    for spec in RULES.values():
        if spec.key not in have:

            def conv(v):
                return (
                    None if v is None else (str(v) if spec.kind is RuleKind.PCT else v)
                )

            session.add(
                RuleDef(
                    key=spec.key,
                    kind=spec.kind.value,
                    description=spec.description,
                    default_value=conv(spec.default),
                    min_value=conv(spec.min),
                    max_value=conv(spec.max),
                )
            )
    await session.flush()


async def load_rules(session: AsyncSession, country_id: int) -> Rules:
    defs = (await session.execute(select(RuleDef))).scalars().all()
    specs: dict[str, RuleSpec] = {}
    for d in defs:
        minimum, maximum = _bound(d.kind, d.min_value), _bound(d.kind, d.max_value)
        if d.key == "labor.max_hours_per_cycle":
            maximum = (
                min(maximum, MAX_WORK_HOURS_PER_DAY)
                if maximum is not None
                else MAX_WORK_HOURS_PER_DAY
            )
        specs[d.key] = RuleSpec(
            d.key,
            RuleKind(d.kind),
            d.default_value,
            tr(d.description),
            minimum,
            maximum,
            d.id,
        )
    rows = (
        await session.execute(
            select(RuleDef.key, Rule.value)
            .join(RuleDef, RuleDef.id == Rule.rule_def_id)
            .where(Rule.country_id == country_id)
        )
    ).all()
    return Rules({k: v for k, v in rows}, specs)


async def _def_id(session: AsyncSession, key: str) -> int:
    rid = (
        await session.execute(select(RuleDef.id).where(RuleDef.key == key))
    ).scalar_one_or_none()
    if rid is None:
        raise NotFound(tr("Unknown decree. Use `gov decrees list` to see the list."))
    return rid


async def set_rule(
    session: AsyncSession,
    country_id: int,
    key: str,
    value: Any,
    *,
    author_id: int,
    cycle: int,
    via: str = "decree",
) -> None:
    rid = await _def_id(session, key)
    row = (
        await session.execute(
            select(Rule).where(Rule.country_id == country_id, Rule.rule_def_id == rid)
        )
    ).scalar_one_or_none()
    old = row.value if row else None
    if row:
        row.value = value
    else:
        await insert_unique(
            session,
            Rule(country_id=country_id, rule_def_id=rid, value=value),
            tr("Another change to this decree is already in progress."),
        )
    session.add(
        RuleChange(
            country_id=country_id,
            rule_def_id=rid,
            old=old,
            new=value,
            author_id=author_id,
            via=via,
            cycle=cycle,
        )
    )
    await session.flush()


async def reset_rule(
    session: AsyncSession, country_id: int, key: str, *, author_id: int, cycle: int
) -> None:
    rid = await _def_id(session, key)
    row = (
        await session.execute(
            select(Rule).where(Rule.country_id == country_id, Rule.rule_def_id == rid)
        )
    ).scalar_one_or_none()
    if row is None:
        return
    session.add(
        RuleChange(
            country_id=country_id,
            rule_def_id=rid,
            old=row.value,
            new=None,
            author_id=author_id,
            cycle=cycle,
        )
    )
    await session.delete(row)

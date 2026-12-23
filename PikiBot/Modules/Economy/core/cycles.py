"""
PikiBot Noncommercial License 1.1.0

(c) Copyright 2026-present, DA-344
"""

from __future__ import annotations

import logging

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from ..domain import bank, companies, government, politics, stats
from ..domain.countries import CountryInfo
from .models import CycleState
from .rules_store import load_rules
from .schemas import Snapshot
from .settings import EconomySettings

_log = logging.getLogger(__name__)

__all__ = ("process_pending_cycles",)


async def _get_last(session: AsyncSession, country_id: int) -> CycleState | None:
    return (
        await session.execute(
            select(CycleState).where(CycleState.country_id == country_id)
        )
    ).scalar_one_or_none()


async def process_cycle(
    session: AsyncSession, settings: EconomySettings, info: CountryInfo, cycle: int
) -> Snapshot:
    """Process one closed country cycle. Each step is idempotent."""
    rules = await load_rules(session, info.id)
    await companies.process_wages(session, info, rules, cycle)
    await companies.close_periods(session, info, cycle)
    await bank.process_installments(session, settings, info, rules, cycle)
    await government.complete_projects(session, info, cycle)
    await government.check_milestones(session, info, cycle)
    data = await stats.snapshot(session, info, cycle)
    await stats.detect_fraud(session, info, cycle)
    await politics.close_proposals(session, info, rules, cycle)
    await politics.close_elections(
        session, info, await load_rules(session, info.id), cycle
    )
    return data


async def process_pending_cycles(
    session: AsyncSession, settings: EconomySettings, info: CountryInfo
) -> list[tuple[int, Snapshot]]:
    """Process pending closed cycles for a country, including cycles missed during a restart."""
    current = info.cycle_now()
    state = await _get_last(session, info.id)
    last = state.last_processed_cycle if state else current - 2
    done: list[tuple[int, Snapshot]] = []
    for cycle in range(max(last + 1, current - settings.max_catchup_cycles), current):
        async with session.begin_nested():
            data = await process_cycle(session, settings, info, cycle)
            if state is None:
                state = CycleState(country_id=info.id, last_processed_cycle=cycle)
                session.add(state)
            else:
                state.last_processed_cycle = cycle
            await session.flush()
        done.append((cycle, data))
        _log.info("Economy[%s]: processed cycle %s", info.guild_id, cycle)
    return done

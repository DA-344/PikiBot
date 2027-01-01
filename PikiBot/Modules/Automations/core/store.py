"""PostgreSQL storage for server automation scripts and channel exclusions."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from sqlalchemy import delete, or_, select, tuple_
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from PikiBot.API import Database

from .i18n import tr
from .models import (
    DisabledSystemRule,
    ExtensionEvent,
    GuildAutomationConfig,
    GuildAutomations,
    SystemRule,
)

MAX_RULES = 20


class AutomationError(ValueError):
    pass


@dataclass(frozen=True)
class SavedRule:
    name: str
    source: str
    enabled: bool


async def list_rules(guild_id: int) -> list[SavedRule]:
    async with Database.acquire() as session:
        rows = await session.execute(
            select(
                GuildAutomations.name, GuildAutomations.source, GuildAutomations.enabled
            )
            .where(GuildAutomations.guild_id == guild_id)
            .order_by(GuildAutomations.name)
        )
        return [SavedRule(*row) for row in rows]


async def get_rule(guild_id: int, name: str) -> SavedRule:
    async with Database.acquire() as session:
        row = await _rule(session, guild_id, name)
        return SavedRule(row.name, row.source, row.enabled)


async def _rule(session: AsyncSession, guild_id: int, name: str) -> GuildAutomations:
    row = await session.scalar(
        select(GuildAutomations).where(
            GuildAutomations.guild_id == guild_id, GuildAutomations.name == name
        )
    )
    if row is None:
        raise AutomationError(tr("No automation with that name exists in this server."))
    return row


async def _lock_config(session: AsyncSession, guild_id: int) -> GuildAutomationConfig:
    await session.execute(
        insert(GuildAutomationConfig)
        .values(id=guild_id, ignored_channels=[])
        .on_conflict_do_nothing(index_elements=[GuildAutomationConfig.id])
    )
    return (
        await session.execute(
            select(GuildAutomationConfig)
            .where(GuildAutomationConfig.id == guild_id)
            .with_for_update()
        )
    ).scalar_one()


async def save_rule(guild_id: int, name: str, source: str) -> None:
    async with Database.acquire() as session:
        await _lock_config(session, guild_id)
        try:
            row = await _rule(session, guild_id, name)
        except AutomationError:
            existing = await session.scalars(
                select(GuildAutomations.id).where(GuildAutomations.guild_id == guild_id)
            )
            if len(existing.all()) >= MAX_RULES:
                raise AutomationError(
                    tr("This server already has {n} automations.", n=MAX_RULES)
                ) from None
            session.add(GuildAutomations(guild_id=guild_id, name=name, source=source))
        else:
            if row.source != source:
                row.source = source
                row.enabled = False


async def set_enabled(guild_id: int, name: str, enabled: bool) -> None:
    async with Database.acquire() as session:
        await _lock_config(session, guild_id)
        row = await _rule(session, guild_id, name)
        row.enabled = enabled


async def delete_rule(guild_id: int, name: str) -> None:
    async with Database.acquire() as session:
        await _lock_config(session, guild_id)
        await session.delete(await _rule(session, guild_id, name))


async def set_ignored(guild_id: int, channel_id: int, ignored: bool) -> None:
    async with Database.acquire() as session:
        config = await _lock_config(session, guild_id)
        channels = set(config.ignored_channels)
        if ignored:
            channels.add(channel_id)
        else:
            channels.discard(channel_id)
        config.ignored_channels = sorted(channels)


async def publish(rules: list[dict[str, Any]], events: list[dict[str, Any]]) -> None:
    """Save what the modules and plugins registered, so that the dashboard can show it."""
    async with Database.acquire() as session:
        await _replace(session, SystemRule, rules)
        await _replace(session, ExtensionEvent, events)


async def _replace(
    session: AsyncSession, model: Any, rows: list[dict[str, Any]]
) -> None:
    """Leave only these rows, without writing the ones that are the same."""
    table = model.__table__
    key = [column.name for column in table.primary_key]
    await session.execute(
        delete(model).where(
            tuple_(*(table.c[name] for name in key)).not_in(
                [tuple(row[name] for name in key) for row in rows]
            )
        )
    )
    if not rows:
        return
    statement = insert(model).values(rows)
    values = {
        column.name: statement.excluded[column.name]
        for column in table.columns
        if column.name not in key
    }
    await session.execute(
        statement.on_conflict_do_update(
            index_elements=key,
            set_=values,
            where=or_(
                *(table.c[name].is_distinct_from(new) for name, new in values.items())
            ),
        )
    )


async def disabled_system(guild_id: int) -> frozenset[tuple[str, str]]:
    """The extension and the name of the system automations that a server disabled."""
    async with Database.acquire() as session:
        rows = await session.execute(
            select(DisabledSystemRule.extension, DisabledSystemRule.name).where(
                DisabledSystemRule.guild_id == guild_id
            )
        )
        return frozenset((extension, name) for extension, name in rows)


async def load_enabled(guild_id: int) -> tuple[frozenset[int], list[SavedRule]]:
    async with Database.acquire() as session:
        config = await session.get(GuildAutomationConfig, guild_id)
        if config is None:
            return frozenset(), []
        rows = await session.execute(
            select(
                GuildAutomations.name, GuildAutomations.source, GuildAutomations.enabled
            )
            .where(
                GuildAutomations.guild_id == guild_id,
                GuildAutomations.enabled.is_(True),
            )
            .order_by(GuildAutomations.name)
        )
        return frozenset(config.ignored_channels), [SavedRule(*row) for row in rows]

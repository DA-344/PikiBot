"""PostgreSQL storage for server automation scripts and channel exclusions."""

from __future__ import annotations

from dataclasses import dataclass

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from PikiBot.API import Database

from .models import GuildAutomationConfig, GuildAutomations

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
        raise AutomationError("No automation with that name exists in this server.")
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
                    f"This server already has {MAX_RULES} automations."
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

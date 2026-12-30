"""
PikiBot Noncommercial License 1.1.0

(c) Copyright 2026-present, DA-344
"""

from __future__ import annotations

import asyncio
import hashlib
import logging
from datetime import timedelta
from typing import TYPE_CHECKING, Any

import msgspec
import rcrd
from sqlalchemy import BigInteger, column, delete, func, select, update, values
from sqlalchemy.dialects.postgresql import insert

from PikiBot.API import Database

from ..wrapper import LavalinkClient, Player, PlayerSnapshot, VoiceClient
from ..wrapper.player import has_listeners, resolve
from .models import MusicPlayerSnapshot

if TYPE_CHECKING:
    from PikiBot.API import Bot

_log = logging.getLogger(__name__)

# After this, people do not expect the music to come back.
MAX_AGE = timedelta(minutes=15)
# Whoever stops the process usually kills it after about 10 seconds.
SAVE_TIMEOUT = 5
SAVE_INTERVAL = 30
GUILD_TIMEOUT = 30
CONCURRENCY = 5


def _is_active(player: Player | None) -> bool:
    return player is not None and (player.current is not None or bool(player.queue))


class PlayerSessions:
    """Stores the players while they have music, and continues them when the bot starts again.

    They are stored every :data:`SAVE_INTERVAL` seconds in case the process is killed, and also
    when the bot stops.
    """

    def __init__(self, bot: Bot, client: LavalinkClient) -> None:
        self.bot = bot
        self.client = client
        self._task: asyncio.Task[None] | None = None
        self._saver: asyncio.Task[None] | None = None
        self._limit = asyncio.Semaphore(CONCURRENCY)
        # The digest of what each row has. It is empty if the row has to be written again.
        self._stored: dict[int, bytes] = {}
        self._writing = asyncio.Lock()

    def start(self) -> None:
        """Continue the stored players once everything is connected, and store the new ones."""
        if self.bot.use_db:
            self._task = asyncio.create_task(self._run(), name="music-sessions")
            self._saver = asyncio.create_task(self._keep_saving(), name="music-snapshots")

    async def stop(self) -> None:
        """Store the players. This has to be called before they are destroyed.

        The ones that were not continued yet stay in the database.
        """
        tasks = [task for task in (self._task, self._saver) if task is not None]
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
        self._task = self._saver = None
        if Database.is_initialized():
            await self._try_save(SAVE_TIMEOUT)

    # ---- storing ----------------------------------------------------------------------------

    async def _keep_saving(self) -> None:
        while True:
            await asyncio.sleep(SAVE_INTERVAL)
            if Database.is_initialized():
                await self._try_save(SAVE_INTERVAL)

    async def _try_save(self, timeout: float) -> None:
        try:
            async with asyncio.timeout(timeout), self._writing:
                await self._save()
        except Exception:
            # It is not known what was written, so the next time everything is.
            self._stored = dict.fromkeys(self._stored, b"")
            _log.exception("Could not store the players")

    async def _save(self) -> None:
        """Write what changed. For most players, that is only the position."""
        active: set[int] = set()
        digests: dict[int, bytes] = {}
        changed: list[dict[str, Any]] = []
        positions: list[tuple[int, int]] = []
        for player in list(self.client.players.values()):
            # Long queues take some time, and the bot has other things to do.
            await asyncio.sleep(0)
            if not _is_active(player):
                continue
            guild_id = player.guild_id
            active.add(guild_id)
            try:
                data, position = await self._take(player)
            except Exception:
                _log.exception("Could not take a snapshot of %r", player)
                continue
            digest = hashlib.sha256(data).digest()
            if self._stored.get(guild_id) == digest:
                positions.append((guild_id, position))
            else:
                digests[guild_id] = digest
                changed.append({"guild_id": guild_id, "data": data, "position": position})

        finished = self._stored.keys() - active
        if not (changed or positions or finished):
            return

        model: Any = MusicPlayerSnapshot
        missing = False
        async with Database.acquire() as session:
            if finished:
                await session.execute(delete(model).where(model.guild_id.in_(finished)))
            if changed:
                query = insert(model).values(changed)
                await session.execute(
                    query.on_conflict_do_update(
                        index_elements=["guild_id"],
                        set_={
                            "data": query.excluded.data,
                            "position": query.excluded.position,
                            "updated_at": func.now(),
                        },
                    )
                )
            if positions:
                new = values(
                    column("guild_id", BigInteger), column("position", BigInteger), name="new"
                ).data(positions)
                result: Any = await session.execute(
                    update(model)
                    .where(model.guild_id == new.c.guild_id)
                    .values(position=new.c.position, updated_at=func.now())
                    .execution_options(synchronize_session=False)
                )
                missing = result.rowcount != len(positions)

        for guild_id in finished:
            del self._stored[guild_id]
        self._stored |= digests
        if missing:
            # Something else deleted rows, such as another process of the bot that was stopping.
            self._stored = dict.fromkeys(self._stored, b"")

    async def _take(self, player: Player) -> tuple[bytes, int]:
        """Get the snapshot of a player without its position, and the position."""
        snapshot = player.create_snapshot()
        state: Any = await resolve(
            self.bot.cache.voice_state(player.guild_id, self.client._user_id)
        )
        if state is not None:
            snapshot.self_mute = state.self_mute
            snapshot.self_deaf = state.self_deaf
        position, snapshot.playback.position = snapshot.playback.position, 0
        return snapshot.encode(), position

    # ---- continuing -------------------------------------------------------------------------

    async def _run(self) -> None:
        # The database connects after loading the modules.
        while not Database.is_initialized():
            await asyncio.sleep(0.5)
        try:
            rows = await self._load()
            if not rows:
                return
            async with asyncio.timeout(MAX_AGE.total_seconds()):
                while not (self.bot.is_ready and self.client.get_ready_nodes()):
                    await asyncio.sleep(0.5)
        except TimeoutError:
            _log.warning("The stored players were not continued: there is no Lavalink node")
            return
        except Exception:
            _log.exception("Could not read the stored players")
            return
        await asyncio.gather(*(self._continue(*row) for row in rows))

    async def _load(self) -> list[tuple[int, bytes, int]]:
        model: Any = MusicPlayerSnapshot
        async with Database.acquire() as session:
            await session.execute(
                delete(model).where(model.updated_at < func.now() - MAX_AGE)
            )
            result = await session.execute(select(model.guild_id, model.data, model.position))
            return [(row.guild_id, row.data, row.position) for row in result]

    async def _continue(self, guild_id: int, data: bytes, position: int) -> None:
        async with self._limit:
            try:
                snapshot = PlayerSnapshot.decode(data)
                snapshot.playback.position = position
                await self._join(guild_id, snapshot)
            except msgspec.DecodeError as error:
                _log.warning("The stored player of %d is not valid: %s", guild_id, error)
            except Exception:
                _log.exception("Could not continue the player of %d", guild_id)
            await self._settle(guild_id)

    async def _settle(self, guild_id: int) -> None:
        """Keep the row if there is a player that updates it, or delete it."""
        model: Any = MusicPlayerSnapshot
        async with self._writing:
            if _is_active(self.client.player_manager.get(guild_id)):
                self._stored.setdefault(guild_id, b"")
                return
            try:
                async with Database.acquire() as session:
                    await session.execute(delete(model).where(model.guild_id == guild_id))
            except Exception:
                _log.exception("Could not delete the stored player of %d", guild_id)
                # This makes the next save delete it.
                self._stored.setdefault(guild_id, b"")
            else:
                self._stored.pop(guild_id, None)

    async def _join(self, guild_id: int, snapshot: PlayerSnapshot) -> None:
        channel = await self._find_channel(guild_id, snapshot.channel_id)
        if channel is None:
            _log.info("The voice channel of %d is not available anymore", guild_id)
            return
        settings = snapshot.inactivity_settings
        if settings.timeout is not None and not await has_listeners(
            self.bot, guild_id, channel.id, settings
        ):
            _log.info("Nobody is waiting for the music of %d", guild_id)
            return
        if self.client.player_manager.get(guild_id) is not None:
            # Somebody already started another one.
            return

        voice = await channel.connect(
            cls=VoiceClient, self_mute=snapshot.self_mute, self_deaf=snapshot.self_deaf
        )
        try:
            await voice.player.load_snapshot(snapshot)
        except Exception:
            await voice.leave()
            raise
        _log.info("Continued the player of %d", guild_id)

    async def _find_channel(
        self, guild_id: int, channel_id: int
    ) -> rcrd.VoiceChannel | rcrd.StageChannel | None:
        # The servers are received one by one after connecting.
        cache = self.bot.cache
        try:
            async with asyncio.timeout(GUILD_TIMEOUT):
                while await resolve(cache.guild(guild_id)) is None:
                    await asyncio.sleep(0.25)
        except TimeoutError:
            return None
        channel: Any = await resolve(cache.channel(channel_id))
        return channel if isinstance(channel, (rcrd.VoiceChannel, rcrd.StageChannel)) else None

"""
PikiBot Noncommercial License 1.1.0

(c) Copyright 2026-present, DA-344
"""

from __future__ import annotations

import asyncio
import logging
from collections import Counter, defaultdict
from contextlib import suppress
from dataclasses import asdict, replace
from datetime import UTC, datetime, timedelta
from time import monotonic
from typing import TYPE_CHECKING, Any

import rcrd

from PikiBot.API import ELEVATED_PERMISSIONS, Database, DatabaseEvent

from . import store, views
from .errors import GiveawayError
from .i18n import PROBLEMS, tr
from .rules import Person, chance, check, draw_order, passes
from .store import GiveawayInfo, NewWinner, Status, WinnerInfo, WinnerStatus

if TYPE_CHECKING:
    from collections.abc import Collection

    from PikiBot.API import Bot

_log = logging.getLogger(__name__)

_IDLE = 30
_RETRY = 30
_RECOUNT = 4
"""Seconds until the participants shown in a message are updated, to not edit it with each one."""
_FLUSH = 10
_VOICE = 30
"""Seconds between two looks at who is in the voice channels, if a giveaway needs it."""
_MESSAGE_GAP = 2
"""Messages sent faster than this count as one, so that spamming does not help."""


class _Unreachable(Exception):
    """The message cannot be sent, and trying again would not help."""


def _explain(error: rcrd.HTTPException, channel_id: int) -> str | None:
    """Explain an error that will not solve itself."""
    match error.status:
        case 403:
            return PROBLEMS["forbidden"].format(channel=channel_id)
        case 404:
            return PROBLEMS["missing"]
        case 400:
            return PROBLEMS["rejected"]
    return None


def _message(http: Any, channel_id: int, message_id: int) -> rcrd.Message:
    """Build a message that can be edited without having to fetch it."""
    return rcrd.Message.from_dict(
        {
            "id": str(message_id),
            "channel_id": str(channel_id),
            "author": {"id": "0", "username": "", "discriminator": "0", "avatar": None},
            "content": "",
            "timestamp": "2026-01-01T00:00:00+00:00",
            "edited_timestamp": None,
            "tts": False,
            "mention_everyone": False,
            "mentions": [],
            "mention_roles": [],
            "attachments": [],
            "embeds": [],
            "pinned": False,
            "type": 0,
        },
        http,
    )


class Giveaways:
    """Starts, ends and updates the giveaways.

    What has to be done is always worked out from the database, so nothing is lost if the bot
    restarts, and changes made in the dashboard are applied in the same way as the ones from Discord.
    """

    def __init__(self, bot: Bot) -> None:
        self.bot = bot
        self._task: asyncio.Task[None] | None = None
        self._wake = asyncio.Event()
        self._jobs: dict[int, asyncio.Task[None]] = {}
        self._not_before: dict[int, float] = {}
        self._recounts: dict[int, float] = {}
        self._closed: dict[int, datetime] = {}
        """The ones whose message already says that nobody else can enter."""
        self._watched = store.Watched({}, {}, frozenset())
        self._reload = True
        self._messages: Counter[tuple[int, int]] = Counter()
        self._voice: Counter[tuple[int, int]] = Counter()
        self._voice_at: dict[int, float] = {}
        self._last_message: dict[tuple[int, int], float] = {}
        self._flush_lock = asyncio.Lock()
        self._unsubscribe = [
            Database.events.subscribe("giveaways", self._on_change),
            # What was left to do while the module was off is done when it is on again.
            Database.events.subscribe("modules", self._on_change),
        ]

    # -- lifecycle

    def start(self) -> None:
        self._task = asyncio.create_task(self._run(), name="giveaways")

    async def stop(self) -> None:
        for unsubscribe in self._unsubscribe:
            unsubscribe()
        tasks = [*self._jobs.values()]
        if self._task is not None:
            tasks.append(self._task)
            self._task = None
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
        if (self._messages or self._watched.voice) and Database.is_initialized():
            try:
                await self.flush()
            except Exception:
                _log.exception("Could not save what people did")

    def _on_change(self, event: DatabaseEvent) -> None:
        self._reload = True
        self._wake.set()

    def wake(self) -> None:
        """Do now what has just been saved, instead of waiting for the notification."""
        self._reload = True
        self._wake.set()

    # -- loop

    async def _run(self) -> None:
        # The database connects after loading the modules.
        while not Database.is_initialized():
            await asyncio.sleep(0.5)
        purge_at = 0.0
        while True:
            delay: float = _IDLE
            try:
                if self._messages or self._voice_due():
                    await self.flush()
                if self._reload:
                    self._reload = False
                    self._watched = await store.watched()
                now = datetime.now(UTC)
                off = await self.bot.switches.disabled_guilds(__name__)
                pending = await store.pending(now, off)
                if pending.next_at is not None:
                    delay = (pending.next_at - now).total_seconds()
                delay = min(delay, self._close_entries(now, off))
                for giveaway_id in {*pending.ids, *self._recounts}:
                    delay = min(
                        delay, self._launch(giveaway_id, giveaway_id in pending.ids)
                    )
                if monotonic() >= purge_at:
                    purge_at = monotonic() + 3600
                    await store.purge(now)
            except Exception:
                _log.exception("Could not check the giveaways")
                delay = _FLUSH
            if self._messages:
                delay = min(delay, _FLUSH)
            with suppress(TimeoutError):
                await asyncio.wait_for(self._wake.wait(), min(max(delay, 0.1), _IDLE))
            self._wake.clear()

    def _close_entries(self, now: datetime, off: Collection[int]) -> float:
        """Update the messages where the time to enter has ended. Returns the seconds until the next.

        After a restart they are updated again, which does nothing.
        """
        delay: float = _IDLE
        closing = self._watched.closing
        self._closed = {k: at for k, at in self._closed.items() if k in closing}
        for giveaway_id, (guild_id, at) in closing.items():
            if guild_id in off or self._closed.get(giveaway_id) == at:
                continue
            left = (at - now).total_seconds()
            if left > 0:
                delay = min(delay, left)
            else:
                self._closed[giveaway_id] = at
                self._recounts[giveaway_id] = 0
        return delay

    def _launch(self, giveaway_id: int, due: bool) -> float:
        """Start working on a giveaway. Returns in how many seconds it has to be checked again."""
        if giveaway_id in self._jobs:
            return _IDLE  # it wakes up the loop when it finishes
        now = monotonic()
        wait = self._not_before.get(giveaway_id, 0) - now
        if not due:
            wait = max(wait, self._recounts[giveaway_id] - now)
        if wait > 0:
            return wait
        self._job(giveaway_id)
        return _IDLE

    def _job(self, giveaway_id: int) -> asyncio.Task[None]:
        recount = self._recounts.pop(giveaway_id, None) is not None

        async def work() -> None:
            # Leaves some time between two updates, even if something keeps it pending.
            gap: float = 1
            try:
                info = await store.get(giveaway_id)
                locale = await self.bot.languages.resolve(info.guild_id)
                with self.bot.use_locale(locale):
                    await self._process(giveaway_id, recount=recount)
            except GiveawayError:
                pass  # it was deleted
            except Exception:
                _log.exception("Giveaway %s failed, it will be retried", giveaway_id)
                gap = _RETRY
                if recount:
                    self._recounts.setdefault(giveaway_id, 0)
            finally:
                self._not_before[giveaway_id] = monotonic() + gap
                self._jobs.pop(giveaway_id, None)
                for key in [k for k, v in self._not_before.items() if v < monotonic()]:
                    del self._not_before[key]
                self._wake.set()

        task = asyncio.create_task(work(), name=f"giveaway-{giveaway_id}")
        self._jobs[giveaway_id] = task
        return task

    async def run(self, giveaway_id: int) -> None:
        """Work on a giveaway now, and wait until it is done."""
        if (current := self._jobs.get(giveaway_id)) is not None:
            await asyncio.wait({current})
        await asyncio.wait({self._jobs.get(giveaway_id) or self._job(giveaway_id)})

    def recount(self, giveaway_id: int) -> None:
        """Update soon the participants shown in the message."""
        if giveaway_id not in self._recounts:
            self._recounts[giveaway_id] = monotonic() + _RECOUNT
            self._wake.set()

    async def _process(self, giveaway_id: int, *, recount: bool) -> None:
        if recount:
            await store.update_count(giveaway_id)
        info = await store.get(giveaway_id)
        now = datetime.now(UTC)
        if info.status == Status.SCHEDULED:
            if info.starts_at is not None and info.starts_at <= now:
                await self._post(info)
            elif info.stale:
                await store.set_stale(giveaway_id, False)  # there is no message yet
            return
        if info.status == Status.RUNNING and info.ends_at and info.ends_at <= now:
            if await store.close(giveaway_id):
                info = await store.get(giveaway_id)
        if info.status == Status.DRAWING:
            winners = [] if info.options.drop else await self._draw(info, info.winners)
            await store.save_winners(giveaway_id, winners)
            info = await store.get(giveaway_id)
        if info.status == Status.ANNOUNCING or any(
            not w.announced for w in info.chosen
        ):
            if info.status in (Status.ANNOUNCING, Status.ENDED):
                await self._announce(info)
                info = await store.get(giveaway_id)
        if info.status == Status.ENDED:
            old = [
                winner
                for winner in info.chosen
                if winner.status == WinnerStatus.REROLL
                or (
                    winner.status == WinnerStatus.PENDING
                    and winner.claim_by is not None
                    and winner.claim_by <= now
                )
            ]
            if old:
                new = await self._draw(
                    info, len(old), exclude={winner.user_id for winner in info.chosen}
                )
                await store.replace(giveaway_id, old, new)
                info = await store.get(giveaway_id)
                await self._announce(info, old)
                info = await store.get(giveaway_id)
        if info.stale or recount:
            await self._edit(info)

    # -- Discord

    async def _channel(self, info: GiveawayInfo) -> rcrd.Messageable:
        cache = self.bot.cache
        channel = cache.channel(info.channel_id)
        if channel is None:
            channel = await self.bot.http.fetch_channel(info.channel_id)
        # The dashboard chooses the channel too, so it is not enough to have an ID.
        if channel.guild_id != info.guild_id or not isinstance(
            channel, rcrd.Messageable
        ):
            raise _Unreachable(PROBLEMS["channel"])
        return channel

    async def _send(self, info: GiveawayInfo, **kwargs: Any) -> rcrd.Message:
        try:
            channel = await self._channel(info)
            return await channel.send(flags=views.COMPONENTS_V2, **kwargs)
        except rcrd.HTTPException as error:
            problem = _explain(error, info.channel_id)
            if problem is None:
                raise
            _log.info("Giveaway %s cannot be sent: %s", info.id, error)
            raise _Unreachable(problem) from error

    async def _post(self, info: GiveawayInfo) -> None:
        now = datetime.now(UTC)
        ends_at = now + timedelta(seconds=info.duration)
        live = replace(info, status=Status.RUNNING, starts_at=now, ends_at=ends_at)
        ping = info.options.ping_role
        try:
            message = await self._send(
                info,
                components=views.giveaway_message(live),
                allowed_mentions={"roles": [str(ping)]} if ping else views.NO_PINGS,
            )
        except _Unreachable as error:
            await store.cancel(info.id, info.guild_id, str(error))
            return
        await store.started(info.id, message.id, now, ends_at)
        self._reload = True

    async def _edit(self, info: GiveawayInfo) -> None:
        await store.set_stale(info.id, False)
        if info.message_id is None:
            return
        try:
            message = _message(self.bot.http, info.channel_id, info.message_id)
            await message.edit(
                components=views.giveaway_message(info), allowed_mentions=views.NO_PINGS
            )
        except rcrd.HTTPException as error:
            problem = _explain(error, info.channel_id)
            if problem is None:
                await store.set_stale(info.id, True)
                raise
            if error.status == 404 and info.status in store.OPEN:
                await store.cancel(info.id, info.guild_id, PROBLEMS["deleted"])
            elif error.status != 404:
                await store.set_problem(info.id, problem)

    async def message_deleted(self, message_id: int, guild_id: int) -> None:
        """Cancel a giveaway if someone deletes its message, as nobody could enter."""
        if message_id not in self._watched.messages:
            return
        giveaway_id = await store.find_by_message(message_id, guild_id)
        if giveaway_id is None:
            return
        info = await store.get(giveaway_id, guild_id)
        if info.message_id == message_id and info.status in store.OPEN:
            await store.cancel(giveaway_id, guild_id, PROBLEMS["deleted"])
            self.wake()

    # -- entering

    async def _person(self, info: GiveawayInfo, member: rcrd.Member) -> Person:
        options, history = info.options, store.History()
        if options.messages or options.voice or options.win_days:
            if options.messages or options.voice:
                await self.flush()
            found = await store.history(info.id, info.guild_id, [member.id])
            history = found[member.id]
        return Person.from_member(member, info.guild_id, **asdict(history))

    async def enter(
        self, giveaway_id: int, guild_id: int, member: rcrd.Member
    ) -> views.Parts:
        """Enter someone, and build the answer they get."""
        info = await store.get(giveaway_id, guild_id)
        if info.status == Status.PAUSED:
            raise GiveawayError(tr("This giveaway is paused. Try again later."))
        if info.status != Status.RUNNING:
            raise GiveawayError(tr("This giveaway has already ended."))
        if info.closed:
            raise GiveawayError(
                tr(
                    "The time to join this giveaway has ended. It ends {when}.",
                    when=views.when(info.ends_at),
                )
            )
        if member.id in (await store.settings(guild_id)).blocked_users:
            raise GiveawayError(tr("You cannot enter the giveaways of this server."))
        options = info.options
        person = await self._person(info, member)
        checks = check(options, person)
        if not passes(checks):
            return views.rejected(checks)
        if options.drop:
            winner = NewWinner(
                person.id, person.name, options.claim_seconds(set(person.roles))
            )
            won, left = await store.catch_drop(giveaway_id, winner)
            self.wake()
            if won:
                text = tr(
                    "## 🎉 You caught it!\nYou won **{prize}**.", prize=info.prize
                )
                return views.card(text, options.color)
            raise GiveawayError(
                tr("You already won this one.")
                if left > 0
                else tr("Too late, there are none left.")
            )
        tickets = options.tickets(set(person.roles))
        new = await store.enter(giveaway_id, person.id, tickets)
        totals = await store.totals(giveaway_id)
        self.recount(giveaway_id)
        odds = chance(tickets, totals.tickets, totals.people, info.winners)
        return views.entered(info, tickets, odds, new=new)

    async def claim(self, giveaway_id: int, guild_id: int, user_id: int) -> str:
        info = await store.get(giveaway_id, guild_id)
        match await store.claim(giveaway_id, user_id):
            case WinnerStatus.PENDING:
                self.wake()
                await self._give_roles(info, user_id)
                return tr(
                    "🎁 **It is yours!** {host} can see that you claimed **{prize}**.",
                    host=f"<@{info.host_id}>",
                    prize=info.prize,
                )
            case WinnerStatus.WON | WinnerStatus.CLAIMED:
                return tr("You already claimed this prize.")
            case WinnerStatus.EXPIRED:
                raise GiveawayError(tr("The time to claim this prize has ended."))
            case WinnerStatus.REROLL | WinnerStatus.REPLACED:
                raise GiveawayError(tr("Someone else was chosen instead of you."))
        raise GiveawayError(tr("This prize is not yours. Good luck next time!"))

    # -- winners

    async def _member(self, guild_id: int, user_id: int) -> rcrd.Member | None:
        """Get a member with their current roles, or ``None`` if they left."""
        try:
            return await self.bot.http.fetch_member(guild_id, user_id)
        except rcrd.NotFound:
            return None

    async def _draw(
        self, info: GiveawayInfo, count: int, *, exclude: Collection[int] = ()
    ) -> list[NewWinner]:
        """Choose winners among the ones who still meet the requirements."""
        await self.flush()
        options = info.options
        blocked = (await store.settings(info.guild_id)).blocked_users
        tickets = await store.entries(info.id)
        for user_id in (*exclude, *blocked):
            tickets.pop(user_id, None)
        if options.perks:
            # They could have got or lost a role after entering.
            cache = self.bot.cache
            for user_id in tickets:
                if (member := cache.member(info.guild_id, user_id)) is not None:
                    tickets[user_id] = options.tickets(set(member.roles))
        winners: list[NewWinner] = []
        order = draw_order(tickets)
        size = max(count, 20)
        for start in range(0, len(order), size):
            chunk = order[start : start + size]
            history = await store.history(info.id, info.guild_id, chunk)
            for user_id in chunk:
                if len(winners) == count:
                    return winners
                member = await self._member(info.guild_id, user_id)
                if member is None:
                    continue
                person = Person.from_member(
                    member, info.guild_id, **asdict(history[user_id])
                )
                if passes(check(options, person)):
                    seconds = options.claim_seconds(set(person.roles))
                    winners.append(NewWinner(user_id, person.name, seconds))
        return winners

    async def _announce(
        self, info: GiveawayInfo, replaced: list[WinnerInfo] | None = None
    ) -> None:
        """Send the results, and give the prizes that do not have to be claimed."""
        waiting = [winner for winner in info.chosen if not winner.announced]
        winners = [winner for winner in waiting if winner.status in store.WINNING]
        ids = [winner.id for winner in waiting]
        message_id = None
        if winners or replaced or info.status == Status.ANNOUNCING:
            try:
                message = await self._send(
                    info,
                    components=views.announcement(info, winners, replaced or []),
                    allowed_mentions={"users": [str(w.user_id) for w in winners]},
                )
                message_id = message.id
            except _Unreachable as error:
                await store.set_problem(info.id, str(error))
        await store.announced(info.id, message_id, ids)
        info = replace(info, announcement_id=message_id or info.announcement_id)
        for winner in winners:
            if winner.status == WinnerStatus.WON:
                await self._give_roles(info, winner.user_id)
            if info.options.dm:
                await self._tell(info, winner)

    async def _tell(self, info: GiveawayInfo, winner: WinnerInfo) -> None:
        cache = self.bot.cache
        guild = cache.guild(info.guild_id)
        server = guild.name if guild is not None else tr("the server")
        try:
            channel = await self.bot.http.create_dm(winner.user_id)
            await channel.send(
                components=views.private_win(info, winner, server),
                flags=views.COMPONENTS_V2,
                allowed_mentions=views.NO_PINGS,
            )
        except rcrd.HTTPException as error:
            # Most of the times, they do not accept direct messages.
            _log.debug("Could not send a DM to a winner: %s", error)

    async def _give_roles(self, info: GiveawayInfo, user_id: int) -> None:
        if not info.options.win_roles:
            return
        try:
            member = await self.bot.http.fetch_member(info.guild_id, user_id)
            for role_id in info.options.win_roles:
                role = await self.role(info.guild_id, role_id)
                if role is None or role.permissions & ELEVATED_PERMISSIONS:
                    problem = PROBLEMS["role"].format(role=role_id)
                    await store.set_problem(info.id, problem)
                    continue
                await member.add_role(
                    role_id,
                    reason=tr("Won a giveaway: {prize}", prize=info.prize)[:400],
                )
        except rcrd.HTTPException as error:
            _log.info("Could not give the roles of giveaway %s: %s", info.id, error)
            if isinstance(error, rcrd.Forbidden):
                await store.set_problem(info.id, PROBLEMS["roles"])

    async def role(self, guild_id: int, role_id: int) -> rcrd.Role | None:
        cache = self.bot.cache
        role = cache.role(guild_id, role_id)
        if role is not None:
            return role
        try:
            return await self.bot.http.fetch_role(guild_id, role_id)
        except rcrd.NotFound:
            return None

    # -- what people do

    def count_message(self, guild_id: int, channel_id: int, user_id: int) -> None:
        counting = self._watched.counting.get(guild_id)
        if not counting:
            return
        places = {channel_id}
        cache = self.bot.cache
        if (channel := cache.channel(channel_id)) is not None:
            # The messages of a thread count as the ones of its channel.
            places.add(getattr(channel, "parent_id", None) or channel_id)
        giveaways = [g for g, only in counting.items() if not only or places & only]
        if not giveaways:
            return
        key, now = (guild_id, user_id), monotonic()
        if now - self._last_message.get(key, float("-inf")) < _MESSAGE_GAP:
            return
        self._last_message[key] = now
        for giveaway_id in giveaways:
            self._messages[giveaway_id, user_id] += 1

    def _voice_due(self) -> bool:
        now = monotonic()
        return any(
            now - self._voice_at.get(guild_id, 0) >= _VOICE
            for guild_id in self._watched.voice
        )

    def _count_voice(self) -> None:
        """Add the time since the last look to who is now in a voice channel with someone else."""
        now, cache = monotonic(), self.bot.cache
        before, self._voice_at = self._voice_at, {}
        for guild_id, giveaways in self._watched.voice.items():
            # It is unknown what they did before the first look, or while the bot was busy.
            last = before.get(guild_id, now)
            seconds = int(min(now - last, 2 * _VOICE))
            self._voice_at[guild_id] = now - (now - last) % 1
            guild = cache.guild(guild_id)
            if guild is None or not seconds:
                continue
            channels: defaultdict[int, list[int]] = defaultdict(list)
            for state in cache.voice_states(guild_id):
                member = cache.member(guild_id, state.user_id) or state.member
                user = member.user if member is not None else None
                if (
                    state.channel_id is not None
                    and state.channel_id != guild.afk_channel_id
                    and not (state.deaf or state.self_deaf)
                    and (user is None or not user.bot)
                ):
                    channels[state.channel_id].append(state.user_id)
            for people in channels.values():
                if len(people) > 1:
                    for giveaway_id in giveaways:
                        for user_id in people:
                            self._voice[giveaway_id, user_id] += seconds

    async def flush(self) -> None:
        """Save what people did since the last time."""
        async with self._flush_lock:
            self._count_voice()
            counts, self._messages = self._messages, Counter()
            voice, self._voice = self._voice, Counter()
            limit = monotonic() - _MESSAGE_GAP
            self._last_message = {
                k: v for k, v in self._last_message.items() if v > limit
            }
            if not counts and not voice:
                return
            try:
                await store.add_activity(counts, voice)
            except BaseException:
                self._messages.update(counts)
                self._voice.update(voice)
                raise

    async def member_left(self, guild_id: int, user_id: int) -> None:
        for giveaway_id in await store.forget_member(guild_id, user_id):
            self.recount(giveaway_id)

"""
PikiBot Noncommercial License 1.1.0

(c) Copyright 2026-present, DA-344
"""

# The votes to change the song when there are more people listening. There is one at a time in each
# server, and they are only in memory because they last some seconds.
from __future__ import annotations

import asyncio
import logging
import secrets
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any, Literal

import lavalink
import rcrd

from ..wrapper import LavalinkClient, Player, PlayerClosedEvent
from ..wrapper.player import resolve
from . import messages, views
from .errors import Problem, explain
from .i18n import N_, language_of, tr
from .options import votes_needed
from .store import Settings
from .views import Parts

if TYPE_CHECKING:
    from PikiBot.API import Bot

_log = logging.getLogger(__name__)
_P = rcrd.Permissions

DURATION = 30


@dataclass(frozen=True)
class Action:
    """Something that may need votes."""

    key: str
    """Asking for the same thing again counts as a vote."""
    rule: Literal["skip", "previous"]
    title: str
    """What it does, such as "skip this song", already translated."""
    run: Callable[[], Awaitable[str]]
    """Does it, and returns what to tell."""


@dataclass(eq=False)
class Poll:
    """A vote in progress."""

    player: Player
    action: Action
    author_id: int
    track: lavalink.AudioTrack | None
    ends_at: float
    id: str = field(default_factory=lambda: secrets.token_hex(6))
    votes: dict[int, bool] = field(default_factory=dict)
    yes: int = 0
    no: int = 0
    needed: int = 1
    result: str | None = None
    message: tuple[int, int] | None = None
    timer: asyncio.Task[None] | None = None


class Polls:
    """Decides who can change the song, and asks the others if it is needed."""

    def __init__(self, bot: Bot, client: LavalinkClient, settings: Settings) -> None:
        self.bot = bot
        self.client = client
        self.settings = settings
        self._polls: dict[int, Poll] = {}
        for event in (lavalink.TrackStartEvent, lavalink.QueueEndEvent, PlayerClosedEvent):
            client.add_event_hook(self._on_change, event=event)

    def stop(self) -> None:
        """Forget every vote."""
        for poll in self._polls.values():
            if poll.timer is not None:
                poll.timer.cancel()
        self._polls.clear()

    # ---- people -----------------------------------------------------------------------------

    async def is_admin(self, member: rcrd.Member) -> bool:
        """Whether somebody can manage the server."""
        permissions = member.permissions
        if permissions is None:  # it is only sent with interactions
            permissions = await member.fetch_permissions()
        return bool(permissions & (_P.MANAGE_GUILD | _P.ADMINISTRATOR))

    async def is_dj(self, guild_id: int, member: rcrd.Member) -> bool:
        """Whether somebody controls the music without asking."""
        roles = (await self.settings.get(guild_id)).dj_roles
        return not roles.isdisjoint(member.roles) or await self.is_admin(member)

    async def listeners(self, player: Player) -> set[int]:
        """The people who can hear the music."""
        found: set[int] = set()
        cache = self.bot.cache
        for state in await resolve(cache.voice_states(player.guild_id)):
            if state.channel_id != player.channel_id or state.deaf or state.self_deaf:
                continue
            member = state.member or await resolve(cache.member(player.guild_id, state.user_id))
            user = member.user if member is not None else None
            if state.user_id != self.client._user_id and not (user is not None and user.bot):
                found.add(state.user_id)
        return found

    # ---- voting -----------------------------------------------------------------------------

    async def _needed(self, player: Player, action: Action, listeners: int) -> int:
        options = await self.settings.get(player.guild_id)
        rule = options.skip_votes if action.rule == "skip" else options.previous_votes
        return votes_needed(rule, listeners)

    async def needs_vote(self, player: Player, member: rcrd.Member, action: Action) -> bool:
        """Whether the others have to agree before doing something."""
        if player.current is None:
            return False
        people = await self.listeners(player) | {member.id}
        if await self._needed(player, action, len(people)) <= 1:
            return False
        return not await self.is_dj(player.guild_id, member)

    async def ask(
        self,
        player: Player,
        member: rcrd.Member,
        action: Action,
        send: Callable[[Parts], Awaitable[Any]],
    ) -> bool:
        """Start a vote, or vote in the current one if it is for the same thing.

        Returns whether it is a new one.
        """
        poll = self._polls.get(player.guild_id)
        if poll is not None:
            if poll.action.key != action.key:
                raise Problem(tr("There is another vote in progress. Wait until it ends."))
            await self.vote(poll.id, member.id, True)
            await self._show(poll)
            return False

        poll = Poll(player, action, member.id, player.current, time.time() + DURATION)
        self._polls[player.guild_id] = poll
        poll.votes[member.id] = True
        try:
            await self._count(poll)
            message = await send(views.poll(poll))
        except BaseException:
            self._forget(poll)
            raise
        if message is not None:
            poll.message = (message.channel_id, message.id)
        if poll.result is None:
            poll.timer = asyncio.create_task(self._expire(poll), name="music-poll")
        else:  # it ended before the message was sent
            await self._show(poll)
        return True

    async def vote(self, poll_id: str, user_id: int, value: bool) -> Poll:
        """Vote, or change the vote. Everything else happens when there are enough."""
        poll = next((poll for poll in self._polls.values() if poll.id == poll_id), None)
        if poll is None:
            raise Problem(tr("That vote already ended."))
        if user_id != poll.author_id and user_id not in await self.listeners(poll.player):
            raise Problem(
                tr(
                    "Only the people listening in <#{channel}> can vote.",
                    channel=poll.player.channel_id,
                )
            )
        poll.votes[user_id] = value
        await self._decide(poll)
        return poll

    async def recheck(self, guild_id: int) -> None:
        """Count the votes again after somebody joins or leaves the channel."""
        if (poll := self._polls.get(guild_id)) is not None:
            before = poll.yes, poll.no, poll.needed
            await self._decide(poll)
            if before != (poll.yes, poll.no, poll.needed) or poll.result is not None:
                await self._show(poll)

    async def _count(self, poll: Poll) -> int:
        """Count the votes of the ones who are still there. Returns how many people are."""
        people = await self.listeners(poll.player) | {poll.author_id}
        votes = [value for user, value in poll.votes.items() if user in people]
        poll.needed = await self._needed(poll.player, poll.action, len(people))
        poll.yes = sum(votes)
        poll.no = len(votes) - poll.yes
        return len(people)

    async def _decide(self, poll: Poll) -> None:
        people = await self._count(poll)
        if self._polls.get(poll.player.guild_id) is not poll:
            return
        if poll.yes >= poll.needed:
            # Nobody else can end it from here.
            self._forget(poll)
            poll.result = "…"
            # It can also be decided by somebody who leaves the channel.
            with await language_of(self.bot, poll.player.guild_id):
                try:
                    poll.result = await poll.action.run()
                except Exception as error:
                    text = explain(error)
                    if text is None:
                        _log.exception("Could not do what a vote decided")
                        text = tr("Something went wrong.")
                    poll.result = f"❌ {text}"
        elif people - poll.no < poll.needed:
            self._forget(poll)
            with await language_of(self.bot, poll.player.guild_id):
                poll.result = tr("The song stays: there are not enough votes.")

    def _forget(self, poll: Poll) -> None:
        if self._polls.get(poll.player.guild_id) is poll:
            del self._polls[poll.player.guild_id]
        if poll.timer is not None and poll.timer is not asyncio.current_task():
            poll.timer.cancel()

    async def _expire(self, poll: Poll) -> None:
        await asyncio.sleep(max(poll.ends_at - time.time(), 0))
        await self._close(poll, N_("The time ended without enough votes."))

    async def _close(self, poll: Poll, result: str) -> None:
        if self._polls.get(poll.player.guild_id) is poll:
            self._forget(poll)
            with await language_of(self.bot, poll.player.guild_id):
                poll.result = tr(result)
            await self._show(poll)

    async def _on_change(self, event: Any) -> None:
        guild_id = event.guild_id if isinstance(event, PlayerClosedEvent) else event.player.guild_id
        poll = self._polls.get(guild_id)
        if poll is not None and (
            isinstance(event, PlayerClosedEvent) or poll.player.current is not poll.track
        ):
            await self._close(poll, N_("The song already ended."))

    async def _show(self, poll: Poll) -> None:
        if poll.message is None:
            return
        with await language_of(self.bot, poll.player.guild_id):
            parts = views.poll(poll)
        try:
            await messages.edit(self.bot.http, poll.message, parts)
        except rcrd.HTTPException as error:
            _log.debug("Could not update a vote: %r", error)

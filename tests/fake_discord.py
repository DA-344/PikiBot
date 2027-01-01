"""
PikiBot Noncommercial License 1.1.0

(c) Copyright 2026-present, DA-344
"""

# Just enough of Discord to test the modules without a token.
from __future__ import annotations

import time
from types import SimpleNamespace
from typing import Any

import rcrd

from PikiBot.API import ModuleSwitches, SystemAutomations
from PikiBot.Core.i18n import answering

GUILD = 100
CHANNEL, STAFF_CHANNEL, FORUM = 200, 201, 202
ROLE, OTHER_ROLE = 300, 301
ME, USER, AGENT, AGENT_2, ADMIN, OTHER_AGENT = 1, 10, 20, 21, 30, 40
_P = rcrd.Permissions
ALL = _P(sum({1 << 10, 1 << 16, 1 << 34, 1 << 36, 1 << 38, 1 << 11}))


def error(status: int, code: int = 0) -> rcrd.HTTPException:
    kinds = {403: rcrd.Forbidden, 404: rcrd.NotFound}
    found: Any = kinds.get(status, rcrd.HTTPException)("fake")
    found.status, found.code = status, code
    return found


class Message:
    def __init__(self, thread: Thread, author_id: int, content: str, kwargs: Any):
        self.discord = thread.discord
        self.channel_id = thread.id
        self.id = thread.discord.new_id()
        self.content, self.kwargs = content, kwargs
        self.author = SimpleNamespace(
            id=author_id, bot=author_id == ME, display_name=f"user{author_id}"
        )
        self.webhook_id = None
        self.kind = rcrd.MessageType.DEFAULT
        self.member = thread.discord.members.get(author_id)
        self.guild_id = GUILD
        self.sticker_items: list[Any] = []
        self.attachments: list[Any] = []
        self.edited_timestamp: str | None = None

    async def edit(self, **kwargs: Any) -> None:
        self.discord.check("edit")
        thread = self.discord.threads.get(self.channel_id)
        if thread is None:
            raise error(404, 10003)
        if thread.archived:
            raise error(400, 50083)
        if self.id not in thread.messages:
            raise error(404, 10008)
        thread.messages[self.id].kwargs |= kwargs

    async def delete(self, **_: Any) -> None:
        self.discord.check("delete")
        self.discord.threads[self.channel_id].messages.pop(self.id, None)


class Thread:
    """A thread, or a text channel."""

    def __init__(self, discord: Discord, id: int, name: str, parent: int | None):
        self.discord, self.id, self.name, self.parent_id = discord, id, name, parent
        self.kind = (
            rcrd.ChannelType.PRIVATE_THREAD if parent else rcrd.ChannelType.GUILD_TEXT
        )
        self.guild_id, self.owner_id = GUILD, ME
        self.archived = self.locked = False
        self.members: set[int] = set()
        self.messages: dict[int, Message] = {}
        self.options: dict[str, Any] = {}
        self.permissions: dict[int, rcrd.Permissions] = {}

    @property
    def __class__(self) -> type:  # so that isinstance() works
        return rcrd.TextChannel

    @property
    def last_message_id(self) -> int | None:
        return max(self.messages, default=None)

    async def fetch_permissions_for(self, user_id: int) -> rcrd.Permissions:
        return self.permissions.get(user_id, ALL)

    async def create_thread(self, name: str, **options: Any) -> Thread:
        self.discord.check("create_thread")
        thread = Thread(self.discord, self.discord.new_id(), name, self.id)
        thread.options = options
        thread.kind = self.discord.thread_kind
        self.discord.threads[thread.id] = thread
        self.discord.check("after_create_thread")
        return thread

    async def add_thread_member(self, user_id: int) -> None:
        self.discord.check("add_member")
        self.members.add(user_id)

    async def remove_thread_member(self, user_id: int) -> None:
        self.members.discard(user_id)

    async def fetch_thread_members(self) -> list[Any]:
        return [SimpleNamespace(user_id=user_id) for user_id in self.members]

    async def send(self, content: str = "", **kwargs: Any) -> Message:
        self.discord.check("send")
        if self.id not in (*self.discord.threads, *self.discord.channels):
            raise error(404, 10003)
        if self.locked:
            raise error(400, 50083)
        self.archived = False
        message = Message(self, ME, content, kwargs)
        self.messages[message.id] = message
        self.discord.check("after_send")
        return message

    async def history(self, *, limit: int, after: int = 0) -> list[Message]:
        found = [m for key, m in self.messages.items() if key > after]
        return sorted(found, key=lambda m: -m.id)[:limit]

    async def edit(self, **changes: Any) -> None:
        self.discord.check("edit_thread")
        for name, value in changes.items():
            setattr(self, name, value)

    async def delete(self, **_: Any) -> None:
        self.discord.check("delete_thread")
        self.discord.threads.pop(self.id, None)

    def says(self, user_id: int, content: str) -> Message:
        message = Message(self, user_id, content, {})
        self.messages[message.id] = message
        return message


class Discord:
    """The bot, its HTTP client and its cache, all in one."""

    def __init__(self) -> None:
        self._last_id = 0
        self.failures: dict[str, list[BaseException | None]] = {}
        self.thread_kind = rcrd.ChannelType.PRIVATE_THREAD
        self.threads: dict[int, Thread] = {}
        self.channels = {
            CHANNEL: Thread(self, CHANNEL, "support", None),
            STAFF_CHANNEL: Thread(self, STAFF_CHANNEL, "staff", None),
        }
        self.members = {
            user_id: self.member(user_id, roles, permissions)
            for user_id, roles, permissions in (
                (USER, [], 0),
                (AGENT, [ROLE], 0),
                (AGENT_2, [ROLE], 0),
                (ADMIN, [], 1 << 5),
                (OTHER_AGENT, [OTHER_ROLE], 0),
            )
        }
        self.http = self.cache = self
        self.user = SimpleNamespace(id=ME)
        self.automations = SystemAutomations()
        self.extensions: list[Any] = []
        bot: Any = self
        self.switches = ModuleSwitches(bot)
        # The language of every server, and what translates to it.
        self.locale = "en"
        self.translator: Any = None
        self.languages = SimpleNamespace(resolve=self._resolve)

    async def _resolve(self, _: int) -> str:
        return self.locale

    def use_locale(self, locale: str | None) -> Any:
        bot: Any = self
        return answering(bot, locale)

    def translator_for(self, _: str) -> Any:
        return self.translator

    def new_id(self) -> int:
        now = (int(time.time() * 1000) - 1420070400000) << 22
        self._last_id = max(self._last_id + 1, now)
        return self._last_id

    def check(self, name: str) -> None:
        """Fail if a test asked for it."""
        if self.failures.get(name) and (found := self.failures[name].pop(0)):
            raise found

    def member(self, user_id: int, roles: list[int], permissions: int = 0) -> Any:
        return SimpleNamespace(
            id=user_id,
            roles=roles,
            permissions=_P(permissions),
            display_name=f"user{user_id}",
            nick=None,
            bot=False,
            user=SimpleNamespace(username=f"name{user_id}"),
            mention=f"<@{user_id}>",
        )

    # cache

    def channel(self, channel_id: int) -> Thread | None:
        return self.channels.get(channel_id)

    def guild(self, guild_id: int) -> Discord | None:
        return self if guild_id == GUILD else None

    # http

    async def fetch_channel(self, channel_id: int) -> Thread:
        raise error(404, 10003)

    async def fetch_member(self, guild_id: int, user_id: int) -> Any:
        self.check("fetch_member")
        if guild_id != GUILD or user_id not in self.members:
            raise error(404)
        return self.members[user_id]

    async def fetch_members(self, *, limit: int, after: int) -> list[Any]:
        found = sorted(self.members.values(), key=lambda m: m.id)
        return [m for m in found if m.id > after][:limit]

    async def fetch_active_threads(self) -> Any:
        return SimpleNamespace(threads=[*self.threads.values()])

    # what replaces the helpers of the runtime

    def thread_at(self, _http: Any, _guild: int, _channel: int, thread_id: int) -> Any:
        gone = Thread(self, thread_id, "gone", CHANNEL)
        return self.threads.get(thread_id) or gone

    def message(self, _http: Any, channel_id: int, message_id: int) -> Any:
        place = self.threads.get(channel_id) or self.channels.get(channel_id)
        gone = Message(Thread(self, channel_id, "gone", CHANNEL), ME, "", {})
        gone.id = message_id
        return place.messages.get(message_id, gone) if place else gone


class Switches:
    """What each server turned off, without the dashboard."""

    def __init__(self) -> None:
        self.off: set[tuple[int, str]] = set()

    async def disabled_modules(self, guild_id: int) -> frozenset[str]:
        return frozenset(module for guild, module in self.off if guild == guild_id)

    async def disabled_guilds(self, module: str) -> frozenset[int]:
        return frozenset(guild for guild, name in self.off if name == module)

    def publish(self) -> None: ...

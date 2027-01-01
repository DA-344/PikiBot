"""
PikiBot Noncommercial License 1.1.0

(c) Copyright 2026-present, DA-344
"""

from __future__ import annotations

import asyncio
import json
import re
from collections.abc import AsyncGenerator, Awaitable, Callable
from contextlib import asynccontextmanager
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
import rcrd
from fake_discord import (
    ADMIN,
    AGENT,
    AGENT_2,
    CHANNEL,
    GUILD,
    ME,
    OTHER_AGENT,
    OTHER_ROLE,
    ROLE,
    STAFF_CHANNEL,
    USER,
    Discord,
    Switches,
    Thread,
    error,
)
from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine

from PikiBot.API import AutomationSignal, Database
from PikiBot.Core.i18n import Translator
from PikiBot.Modules.Support.bundles.tickets import TicketBundle, _answers
from PikiBot.Modules.Support.core import runtime, store, views
from PikiBot.Modules.Support.core.automations import register
from PikiBot.Modules.Support.core.errors import SupportError
from PikiBot.Modules.Support.core.options import Field, Options, is_emoji, load_options
from PikiBot.Modules.Support.core.runtime import SupportDesk
from PikiBot.Modules.Support.core.store import Actor, Status, TicketInfo

SALES, BILLING = 1, 2
LOCALES = Path(runtime.__file__).parents[1] / "locales"


async def sql(query: str, **values: Any) -> list[Any]:
    async with Database.acquire() as session:
        result: Any = await session.execute(text(query), values)
        return [*result.all()] if result.returns_rows else []


class World:
    """A server with two departments, and what the tests do in it."""

    def __init__(self, discord: Discord) -> None:
        self.discord = discord
        self.desk: Any = SupportDesk(discord)  # ty: ignore[invalid-argument-type]
        self.sources = 0

    async def configure(self, department: int = SALES, **options: Any) -> None:
        await sql(
            "UPDATE support_department SET options = :options WHERE id = :id",
            options=json.dumps({"max_open": 20, **options}),
            id=department,
        )

    async def load(self) -> None:
        await self.desk._load_teams()
        for guild_id in [*self.desk._to_sync]:
            await self.desk._sync_agents(guild_id)

    async def open(
        self, user_id: int = USER, *, source: int | None = None, department: int = SALES
    ) -> TicketInfo:
        self.sources += 1
        source = source or self.sources
        departments = {item.id: item for item in await store.departments(GUILD)}
        return await self.desk.open(
            departments[department],
            self.discord.members[user_id],
            source,
            "It does not work",
            [["Which one?", "All of them"]],
        )

    async def settle(self) -> None:
        """Do everything that is pending, like the loop does."""
        for _ in range(10):
            while self.desk._jobs:
                await asyncio.gather(*self.desk._jobs.values())
            self.desk._not_before.clear()
            tickets = {
                *await store.stale_tickets(),
                *await store.pending_actions(),
                *self.desk._behind,
            }
            for ticket_id in tickets:
                self.desk._launch(ticket_id, self.desk._process, ticket_id)
            for panel in await store.stale_panels():
                self.desk._launch(("panel", panel.id), self.desk._publish, panel)
            if not self.desk._jobs:
                return
        raise AssertionError("it never ends")

    async def actor(self, user_id: int) -> Actor:
        return await self.desk.actor(GUILD, self.discord.members[user_id])

    async def do(
        self, user_id: int, info: TicketInfo, kind: str, **data: Any
    ) -> TicketInfo:
        result = await self.desk.perform(
            await self.actor(user_id), info.id, GUILD, kind, data
        )
        await self.settle()
        return result

    async def ask(
        self, user_id: int, info: TicketInfo, kind: str, guild: int = GUILD, **data: Any
    ) -> str | None:
        """Ask for something from the dashboard. Returns the error."""
        [(action_id,)] = await sql(
            "INSERT INTO support_action (guild_id, ticket_id, actor_id, kind, data) "
            "VALUES (:guild, :ticket, :actor, :kind, :data) RETURNING id",
            guild=guild,
            ticket=info.id,
            actor=user_id,
            kind=kind,
            data=json.dumps(data),
        )
        await self.settle()
        rows = await sql("SELECT error FROM support_action WHERE id = :i", i=action_id)
        return rows[0][0] if rows else None

    async def hear(self, thread: Thread, user_id: int, content: str) -> int:
        message = thread.says(user_id, content)
        await self.desk.message_sent(message)
        await self.settle()
        return message.id

    def thread(self, info: TicketInfo) -> Thread:
        assert info.thread_id is not None
        return self.discord.threads[info.thread_id]


type Scenario = Callable[[World], Awaitable[None]]


@pytest.fixture
def play(
    database_url: str, monkeypatch: pytest.MonkeyPatch
) -> Callable[[Scenario], None]:
    @asynccontextmanager
    async def world() -> AsyncGenerator[World]:
        await Database.connect(create_async_engine(database_url))
        discord = Discord()
        monkeypatch.setattr(runtime, "_thread_at", discord.thread_at)
        monkeypatch.setattr(runtime, "_message", discord.message)
        try:
            await sql(
                "TRUNCATE support_guild, support_department, support_panel, support_ticket CASCADE"
            )
            for department, name, role in (
                (SALES, "Sales", ROLE),
                (BILLING, "Billing", OTHER_ROLE),
            ):
                await sql(
                    "INSERT INTO support_department (id, guild_id, name, channel_id, agent_roles) "
                    "VALUES (:id, :guild, :name, :channel, ARRAY[CAST(:role AS bigint)])",
                    id=department,
                    guild=GUILD,
                    name=name,
                    channel=CHANNEL,
                    role=role,
                )
            found = World(discord)
            await found.configure()
            await found.load()
            yield found
            await found.desk.stop()
        finally:
            await Database.close()

    def run(scenario: Scenario) -> None:
        async def main() -> None:
            async with world() as found:
                await scenario(found)

        asyncio.run(main())

    return run


# -- opening


def test_open(play: Any) -> None:
    async def scenario(world: World) -> None:
        info = await world.open()
        await world.settle()
        thread = world.thread(info)
        assert thread.kind == rcrd.ChannelType.PRIVATE_THREAD
        assert thread.options["kind"] == rcrd.ChannelType.PRIVATE_THREAD
        assert thread.options["invitable"] is False
        assert thread.members == {USER, AGENT, AGENT_2}
        assert "does not work" not in thread.name
        assert (info.number, info.status) == (1, Status.OPEN)
        assert info.answers == [["Which one?", "All of them"]]

    play(scenario)


def test_numbers_and_limits_are_safe_at_the_same_time(play: Any) -> None:
    async def scenario(world: World) -> None:
        await world.configure(max_open=3)
        results = await asyncio.gather(
            *(world.open() for _ in range(8)), return_exceptions=True
        )
        opened = [item for item in results if isinstance(item, TicketInfo)]
        assert len(opened) == 3 == len(world.discord.threads)
        assert len({item.number for item in opened}) == 3
        assert all(
            isinstance(item, SupportError)
            for item in results
            if not isinstance(item, TicketInfo)
        )

    play(scenario)


def test_the_same_interaction_opens_one_ticket(play: Any) -> None:
    async def scenario(world: World) -> None:
        results = await asyncio.gather(
            world.open(source=7), world.open(source=7), return_exceptions=True
        )
        assert sum(isinstance(item, TicketInfo) for item in results) == 1
        assert len(world.discord.threads) == 1

    play(scenario)


@pytest.mark.parametrize("step", ["create_thread", "add_member", "send"])
def test_nothing_is_left_if_discord_fails(play: Any, step: str) -> None:
    async def scenario(world: World) -> None:
        world.discord.failures[step] = [error(500)]
        with pytest.raises(SupportError):
            await world.open()
        assert not world.discord.threads
        assert await sql("SELECT 1 FROM support_ticket") == []

    play(scenario)


def test_nothing_is_left_if_the_database_fails(
    play: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def scenario(world: World) -> None:
        async def fail(*_: Any) -> None:
            raise ConnectionError

        monkeypatch.setattr(store, "opened", fail)
        with pytest.raises(ConnectionError):
            await world.open()
        assert not world.discord.threads
        assert await sql("SELECT 1 FROM support_ticket") == []

    play(scenario)


def test_a_public_thread_is_never_used(play: Any) -> None:
    async def scenario(world: World) -> None:
        world.discord.thread_kind = rcrd.ChannelType.PUBLIC_THREAD
        with pytest.raises(SupportError):
            await world.open()
        assert not world.discord.threads

    play(scenario)


def test_an_interrupted_ticket_is_cleaned_after_a_restart(play: Any) -> None:
    async def scenario(world: World) -> None:
        [department, _] = await store.departments(GUILD)
        info = await store.reserve(
            department,
            requester_id=USER,
            requester_name="x",
            source_id=1,
            subject="abc",
            answers=[],
        )
        # The bot stopped before saving the ID of the thread.
        channel = world.discord.channels[CHANNEL]
        thread = await channel.create_thread(world.desk._thread_name(info))
        other = await channel.create_thread("ticket-9999")
        old = datetime.now(UTC) - timedelta(minutes=5, seconds=2)
        await store.update_ticket(info.id, created_at=old)
        thread.id = (int(old.timestamp() * 1000) - 1420070400000) << 22
        world.discord.threads = {thread.id: thread, other.id: other}
        await world.desk._tick()
        assert [*world.discord.threads] == [other.id]
        assert await sql("SELECT 1 FROM support_ticket") == []

    play(scenario)


def test_missing_permissions_are_explained(play: Any) -> None:
    async def scenario(world: World) -> None:
        channel = world.discord.channels[CHANNEL]
        channel.permissions[ME] = rcrd.Permissions.VIEW_CHANNEL
        with pytest.raises(SupportError, match="Create Private Threads"):
            await world.open()
        problem = await sql("SELECT problem FROM support_department WHERE id = 1")
        assert "Manage Threads" in problem[0][0]
        del channel.permissions[ME]
        await world.open()
        assert await sql(
            "SELECT 1 FROM support_department WHERE id = 1 AND problem IS NULL"
        )
        channel.permissions[USER] = rcrd.Permissions(0)
        with pytest.raises(SupportError, match="do not have access"):
            await world.open()

    play(scenario)


def test_requirements(play: Any) -> None:
    async def scenario(world: World) -> None:
        await world.configure(required_roles=[ROLE])
        with pytest.raises(SupportError):
            await world.open()
        await world.configure(blocked_roles=[ROLE])
        with pytest.raises(SupportError):
            await world.open(AGENT)
        await sql("UPDATE support_department SET enabled = false")
        with pytest.raises(SupportError):
            await world.open()

    play(scenario)


@pytest.mark.parametrize("mode", ["round_robin", "least_active"])
def test_tickets_are_shared_out(play: Any, mode: str) -> None:
    async def scenario(world: World) -> None:
        await world.configure(assign=mode)
        infos = await asyncio.gather(*(world.open() for _ in range(6)))
        people = [info.assignee_id for info in infos]
        assert people.count(AGENT) == people.count(AGENT_2) == 3

    play(scenario)


# -- the conversation


def test_status_follows_the_conversation(play: Any) -> None:
    async def scenario(world: World) -> None:
        info = await world.open()
        thread = world.thread(info)
        await world.hear(thread, AGENT, "Hello")
        info = await store.get(info.id)
        assert info.status == Status.WAITING_REQUESTER and info.first_response_at
        await world.hear(thread, USER, "Hi")
        assert (await store.get(info.id)).status == Status.WAITING_SUPPORT
        await world.do(AGENT, info, "status", status="resolved")
        await world.hear(thread, USER, "It fails again")
        info = await store.get(info.id)
        assert info.status == Status.WAITING_SUPPORT and info.resolved_at is None
        rows = await sql("SELECT staff, content FROM support_message ORDER BY id")
        assert rows == [(True, "Hello"), (False, "Hi"), (False, "It fails again")]

    play(scenario)


def test_messages_can_be_edited_and_deleted(play: Any) -> None:
    async def scenario(world: World) -> None:
        info = await world.open()
        thread = world.thread(info)
        first = await world.hear(thread, USER, "one")
        second = await world.hear(thread, USER, "two")
        # The same event twice.
        await world.desk.message_sent(thread.messages[first])
        thread.messages[first].content = "uno"
        thread.messages[first].edited_timestamp = "2026-12-24T10:00:00+00:00"
        await world.desk.message_edited(thread.messages[first])
        await world.desk.messages_deleted(thread.id, [second])
        assert await sql("SELECT content FROM support_message") == [("uno",)]
        # Another channel is not saved.
        await world.desk.message_sent(world.discord.channels[CHANNEL].says(USER, "no"))
        assert len(await sql("SELECT 1 FROM support_message")) == 1

    play(scenario)


def test_what_was_missed_is_recovered(play: Any) -> None:
    async def scenario(world: World) -> None:
        info = await world.open()
        thread = world.thread(info)
        first = await world.hear(thread, USER, "one")
        await world.hear(thread, AGENT, "two")
        # While the bot is stopped, one is deleted and another is sent.
        del thread.messages[first]
        thread.says(USER, "three")
        world.desk = SupportDesk(world.discord)  # ty: ignore[invalid-argument-type]
        world.desk._threads = await store.threads()
        await world.load()
        available: list[Any] = [thread]
        await world.desk.guild_available(GUILD, available)
        await world.settle()
        rows = await sql("SELECT content FROM support_message ORDER BY id")
        assert rows == [("two",), ("three",)]
        assert (await store.get(info.id)).status == Status.WAITING_SUPPORT

    play(scenario)


# -- what the dashboard asks for


def test_reply_from_the_dashboard(play: Any) -> None:
    async def scenario(world: World) -> None:
        info = await world.open()
        thread = world.thread(info)
        assert await world.ask(AGENT, info, "reply", text="Hello @everyone") is None
        sent = thread.messages[max(thread.messages)]
        assert sent.author.id == ME and "user20" in sent.content
        assert "parse" not in sent.kwargs["allowed_mentions"]
        rows = await sql("SELECT id, author_id, web, staff FROM support_message")
        assert rows == [(sent.id, AGENT, True, True)]
        assert (await store.get(info.id)).status == Status.WAITING_REQUESTER
        # Someone else cannot delete it.
        assert await world.ask(AGENT_2, info, "delete_reply", message=sent.id)
        assert await world.ask(AGENT, info, "delete_reply", message=sent.id) is None
        assert sent.id not in thread.messages
        assert await sql("SELECT 1 FROM support_message") == []

    play(scenario)


def test_a_reply_is_not_sent_twice(play: Any) -> None:
    async def scenario(world: World) -> None:
        info = await world.open()
        await world.settle()
        thread = world.thread(info)
        before = len(thread.messages)
        # Discord sends it, but the answer is lost.
        world.discord.failures["after_send"] = [error(500)]
        assert await world.ask(AGENT, info, "reply", text="Hello") is None
        assert len(thread.messages) == before + 1
        # The same text on purpose is another answer.
        assert await world.ask(AGENT, info, "reply", text="Hello") is None
        assert len(thread.messages) == before + 2

    play(scenario)


def test_permissions_are_checked_again(play: Any) -> None:
    async def scenario(world: World) -> None:
        info = await world.open()
        for kind, data in (
            ("reply", {"text": "x"}),
            ("note", {"text": "x"}),
            ("claim", {}),
            ("priority", {"priority": "urgent"}),
            ("transfer", {"department": BILLING}),
            ("add", {"user": ADMIN}),
            ("tags", {"tags": ["x"]}),
            ("status", {"status": "escalated"}),
            ("erase", {}),
            ("recover", {}),
            ("join", {}),
        ):
            for user in (USER, OTHER_AGENT):
                assert await world.ask(user, info, kind, GUILD, **data), (kind, user)
            assert await world.ask(ADMIN, info, kind, guild=999, **data)
        # Someone who has just lost the role.
        assert await world.ask(AGENT, info, "note", text="x") is None
        world.discord.members[AGENT].roles = []
        assert await world.ask(AGENT, info, "note", text="x")
        assert len(await sql("SELECT 1 FROM support_note")) == 1

    play(scenario)


def test_invalid_actions_do_not_block_the_rest(play: Any) -> None:
    async def scenario(world: World) -> None:
        info = await world.open()
        for kind, data in (
            ("status", {"status": "creating"}),
            ("status", {"status": "x"}),
            ("status", {}),
            ("priority", {"priority": 3}),
            ("nothing", {}),
            ("assign", {"user": "abc"}),
            ("assign", {"user": USER}),
            ("reply", {"text": "x" * 1801}),
        ):
            assert await world.ask(AGENT, info, kind, GUILD, **data), (kind, data)
        assert await world.ask(AGENT, info, "claim") is None

    play(scenario)


def test_notes_never_reach_discord(play: Any) -> None:
    async def scenario(world: World) -> None:
        info = await world.open()
        assert await world.ask(AGENT, info, "note", text="SECRET") is None
        [(note,)] = await sql("SELECT id FROM support_note")
        assert await world.ask(AGENT_2, info, "edit_note", note=note, text="x")
        assert (
            await world.ask(AGENT, info, "edit_note", note=note, text="SECRET 2")
            is None
        )
        await world.do(AGENT, info, "status", status="closed")
        sent = [*world.discord.threads.values(), *world.discord.channels.values()]
        everything = [
            (
                message.content,
                [part.to_dict() for part in message.kwargs.get("components", ())],
            )
            for place in sent
            for message in place.messages.values()
        ]
        assert everything and "SECRET" not in str(everything)
        assert "SECRET" not in str(await sql("SELECT * FROM support_event"))

    play(scenario)


# -- working on a ticket


def test_only_one_agent_can_claim(play: Any) -> None:
    async def scenario(world: World) -> None:
        info = await world.open()
        people = [await world.actor(user) for user in (AGENT, AGENT_2)]
        results = await asyncio.gather(
            *(store.claim(info.id, GUILD, actor) for actor in people),
            return_exceptions=True,
        )
        assert sum(isinstance(item, SupportError) for item in results) == 1
        assert (await store.get(info.id)).status == Status.IN_PROGRESS

    play(scenario)


def test_close_and_reopen(play: Any) -> None:
    async def scenario(world: World) -> None:
        info = await world.open()
        thread = world.thread(info)
        await world.do(USER, info, "status", status="closed")
        assert thread.archived and thread.locked
        info = await store.get(info.id)
        assert info.status == Status.CLOSED and info.closed_at and info.locked
        assert not world.desk.follows(thread.id)
        with pytest.raises(SupportError):
            await world.do(AGENT, info, "priority", priority="high")
        assert await world.ask(AGENT, info, "reply", text="x")
        await world.do(USER, info, "status", status="waiting_support")
        assert not thread.archived and not thread.locked
        assert world.desk.follows(thread.id)
        assert (await store.get(info.id)).closed_at is None

    play(scenario)


def test_closing_is_retried(play: Any) -> None:
    async def scenario(world: World) -> None:
        info = await world.open()
        await world.settle()
        world.discord.failures["edit_thread"] = [error(503)]
        await world.do(AGENT, info, "status", status="closed")
        assert world.thread(info).locked

    play(scenario)


def test_an_archived_thread_does_not_close_the_ticket(play: Any) -> None:
    async def scenario(world: World) -> None:
        info = await world.open()
        thread = world.thread(info)
        await world.settle()
        thread.archived = True
        await world.do(AGENT, info, "priority", priority="high")
        info = await store.get(info.id)
        assert info.status == Status.OPEN and not thread.archived and not info.problem

    play(scenario)


def test_transfer_changes_the_team(play: Any) -> None:
    async def scenario(world: World) -> None:
        info = await world.open()
        await world.do(AGENT, info, "claim")
        await world.do(AGENT, info, "transfer", department=BILLING)
        info = await store.get(info.id)
        assert info.department_id == BILLING and info.assignee_id is None
        assert world.thread(info).members == {USER, OTHER_AGENT}
        with pytest.raises(SupportError):
            await world.do(AGENT, info, "claim")

    play(scenario)


def test_people(play: Any) -> None:
    async def scenario(world: World) -> None:
        info = await world.open()
        await world.do(AGENT, info, "add", user=ADMIN)
        assert ADMIN in world.thread(info).members
        await world.hear(world.thread(info), ADMIN, "I am with them")
        assert await sql("SELECT staff FROM support_message") == [(False,)]
        await world.do(AGENT, info, "remove", user=ADMIN)
        assert ADMIN not in world.thread(info).members
        with pytest.raises(SupportError):
            await world.do(AGENT, info, "add", user=12345)
        world.discord.failures["add_member"] = [error(403)]
        assert await world.ask(AGENT, info, "add", user=ADMIN)
        assert not (await store.get(info.id)).participants

    play(scenario)


def test_a_deleted_thread_can_be_recovered(play: Any) -> None:
    async def scenario(world: World) -> None:
        info = await world.open()
        await world.settle()
        old = info.thread_id
        assert old is not None
        await world.hear(world.thread(info), USER, "one")
        del world.discord.threads[old]
        await world.desk.thread_deleted(old)
        info = await store.get(info.id)
        assert info.thread_id is None and info.status != Status.CLOSED
        assert await world.ask(AGENT, info, "reply", text="x")
        assert await world.ask(AGENT, info, "recover") is None
        assert await world.ask(AGENT, info, "recover")
        info = await store.get(info.id)
        await world.hear(world.thread(info), USER, "two")
        assert USER in world.thread(info).members
        assert len(await sql("SELECT 1 FROM support_message")) == 2

    play(scenario)


def test_a_deleted_channel_does_not_delete_the_tickets(play: Any) -> None:
    async def scenario(world: World) -> None:
        info = await world.open()
        await world.desk.channel_deleted(CHANNEL, GUILD)
        assert (await store.get(info.id)).thread_id is None
        assert not world.desk._threads

    play(scenario)


def test_the_team_follows_the_roles(play: Any) -> None:
    async def scenario(world: World) -> None:
        info = await world.open()
        await world.settle()
        await world.do(AGENT, info, "claim")
        member = world.discord.members[AGENT]
        member.roles = []
        await world.desk.member_changed(GUILD, member)
        info = await store.get(info.id)
        assert info.assignee_id is None and AGENT not in world.thread(info).members
        assert {*await store.agents(GUILD)} == {AGENT_2, OTHER_AGENT}
        member.roles = [OTHER_ROLE]
        await world.desk.member_changed(GUILD, member)
        assert (await store.agents(GUILD))[AGENT] == {BILLING}
        await world.desk.member_left(GUILD, AGENT)
        assert AGENT not in await store.agents(GUILD)

    play(scenario)


def test_the_requester_leaves(play: Any) -> None:
    async def scenario(world: World) -> None:
        info = await world.open()
        await world.settle()

        async def noted() -> int:
            query = "SELECT 1 FROM support_event WHERE kind = 'requester_left'"
            return len(await sql(query))

        await world.desk.member_left(GUILD, USER)
        assert await noted() == 1
        # With the module of automations, a server can choose if it is written.
        world.discord.automations.attach(SimpleNamespace())  # ty: ignore[invalid-argument-type]
        await world.desk.member_left(GUILD, USER)
        assert await noted() == 1
        signal = AutomationSignal("member leave", GUILD, {"user": USER}, {})
        await world.desk.requester_left(signal)
        assert await noted() == 2
        assert (await store.get(info.id)).status == Status.OPEN

    play(scenario)


def test_automations_know_about_the_tickets(play: Any) -> None:
    async def scenario(world: World) -> None:
        told: list[tuple[str, Any]] = []

        class Runner:
            def dispatch_event(self, event: Any, guild_id: int, values: Any) -> None:
                assert guild_id == GUILD
                told.append((event.name, values))

            def __getattr__(self, name: str) -> Any:
                return lambda *_: None

        registry = world.discord.automations
        registry.attach(Runner())  # ty: ignore[invalid-argument-type]
        world.desk.events = register(world.discord, world.desk)  # ty: ignore[invalid-argument-type]
        await world.configure(escalate=True, targets={"normal": {"response": 5}})
        info = await world.open()
        await world.settle()
        name, values = told.pop()
        assert name == "ticket open" and not told
        assert values["ticket"] == {
            "number": info.number,
            "department": "Sales",
            "priority": "normal",
        }
        assert values["member"] == {
            "id": USER,
            "name": f"name{USER}",
            "display_name": f"user{USER}",
        }
        await sql("UPDATE support_ticket SET response_due = now() - interval '1 day'")
        await world.desk._tick()
        await world.settle()
        await world.desk._tick()
        await world.do(AGENT, info, "status", status="resolved")
        await world.do(AGENT, info, "priority", priority="high")
        del world.discord.members[USER]  # they left
        await world.do(AGENT, info, "status", status="closed")
        await world.do(AGENT, info, "status", status="open")
        assert [name for name, _ in told] == [
            "ticket escalate",
            "ticket resolve",
            "ticket close",
        ]
        assert told[-1][1]["member"]["id"] == USER

    play(scenario)


def test_people_without_a_role(play: Any) -> None:
    async def scenario(world: World) -> None:
        await store.set_team(BILLING, GUILD, {ADMIN})
        with pytest.raises(SupportError):
            await store.set_team(BILLING, GUILD + 1, {ADMIN})
        await world.load()
        assert (await store.agents(GUILD))[ADMIN] == {BILLING}
        [_, department] = await store.departments(GUILD)
        shown = [part.to_dict() for part in views.team([department], department)]
        assert str(ADMIN) in str(shown)

    play(scenario)


# -- what happens by itself


def test_targets_are_announced_once(play: Any) -> None:
    async def scenario(world: World) -> None:
        await world.configure(
            targets={"normal": {"response": 5}},
            notify_channel=STAFF_CHANNEL,
            escalate=True,
        )
        info = await world.open()
        await world.settle()
        staff = world.discord.channels[STAFF_CHANNEL]
        assert len(staff.messages) == 1
        await sql(
            "UPDATE support_ticket SET response_due = now() - interval '1 second'"
        )
        for _ in range(3):
            await world.desk._tick()
            await world.settle()
        assert len(staff.messages) == 2
        assert (await store.get(info.id)).status == Status.ESCALATED

    play(scenario)


def test_waiting_for_the_requester_stops_the_clock(play: Any) -> None:
    async def scenario(world: World) -> None:
        await world.configure(targets={"normal": {"resolution": 60}})
        info = await world.open()
        [(due,)] = await sql("SELECT resolution_due FROM support_ticket")
        await world.do(AGENT, info, "status", status="waiting_requester")
        await sql("UPDATE support_ticket SET paused_at = now() - interval '2 hours'")
        await world.do(AGENT, info, "status", status="in_progress")
        [(later,)] = await sql("SELECT resolution_due FROM support_ticket")
        assert timedelta(hours=2) <= later - due < timedelta(hours=2, minutes=1)
        # Changing the priority and back keeps the pause.
        await world.do(AGENT, info, "priority", priority="high")
        await world.do(AGENT, info, "priority", priority="normal")
        [(again,)] = await sql("SELECT resolution_due FROM support_ticket")
        assert abs(again - later) < timedelta(seconds=2)

    play(scenario)


def test_inactive_tickets_are_closed_and_then_erased(play: Any) -> None:
    async def scenario(world: World) -> None:
        info = await world.open()
        thread = world.thread(info)
        await world.hear(thread, USER, "one")
        await sql("UPDATE support_ticket SET active_at = now() - interval '10 days'")
        await world.desk._tick()
        # The team has to answer, so it stays.
        assert (await store.get(info.id)).status == Status.OPEN
        await world.do(AGENT, info, "status", status="waiting_requester")
        await sql("UPDATE support_ticket SET active_at = now() - interval '4 days'")
        await world.desk._tick()
        await world.settle()
        assert (await store.get(info.id)).status == Status.CLOSED and thread.locked
        assert await world.ask(AGENT, info, "note", text="x") is None
        await sql("UPDATE support_ticket SET closed_at = now() - interval '31 days'")
        await world.desk._tick()
        info = await store.get(info.id)
        assert info.erased_at and not info.subject and not info.answers
        for table in ("support_message", "support_note"):
            assert await sql(f"SELECT 1 FROM {table}") == []
        with pytest.raises(SupportError):
            await world.do(USER, info, "status", status="open")
        await sql("UPDATE support_ticket SET closed_at = now() - interval '2 years'")
        await store.purge()
        assert await sql("SELECT 1 FROM support_ticket") == []

    play(scenario)


# -- panels


def test_panels(play: Any) -> None:
    async def scenario(world: World) -> None:
        channel = world.discord.channels[CHANNEL]
        await sql(
            "INSERT INTO support_panel (id, guild_id, name, channel_id, title, color, departments) "
            "VALUES (1, :guild, 'x', :channel, 'Help', 1, '{1,2,99}')",
            guild=GUILD,
            channel=CHANNEL,
        )
        # Even if two changes arrive at the same time.
        await world.settle()
        [message] = channel.messages.values()
        assert "sd:open:2" in str([p.to_dict() for p in message.kwargs["components"]])
        await sql(
            "UPDATE support_panel SET channel_id = :c, stale = true", c=STAFF_CHANNEL
        )
        world.discord.threads |= world.discord.channels
        await world.settle()
        assert not channel.messages
        assert len(world.discord.channels[STAFF_CHANNEL].messages) == 1
        await sql("UPDATE support_panel SET enabled = false, stale = true")
        await world.settle()
        assert not world.discord.channels[STAFF_CHANNEL].messages
        await sql("UPDATE support_panel SET enabled = true, stale = true")
        await world.settle()
        assert len(world.discord.channels[STAFF_CHANNEL].messages) == 1
        await sql(
            "UPDATE support_panel SET enabled = true, stale = true, channel_id = 999"
        )
        await world.settle()
        [(problem,)] = await sql("SELECT problem FROM support_panel")
        assert "channel" in problem
        await sql("UPDATE support_panel SET removed = true, stale = true")
        await world.settle()
        assert await sql("SELECT 1 FROM support_panel") == []

    play(scenario)


# -- the loop


def test_the_loop_does_what_is_asked(play: Any) -> None:
    async def scenario(world: World) -> None:
        info = await world.open()
        world.desk.start()
        for user_id in (AGENT, AGENT_2):
            await sql(
                "INSERT INTO support_action (guild_id, ticket_id, actor_id, kind, data) "
                "VALUES (:g, :t, :a, 'reply', '{\"text\": \"Hello\"}')",
                g=GUILD,
                t=info.id,
                a=user_id,
            )
        world.desk.wake()
        for _ in range(50):
            if not await sql("SELECT 1 FROM support_action"):
                break
            await asyncio.sleep(0.1)
        rows = await sql("SELECT author_id FROM support_message ORDER BY id")
        assert rows == [(AGENT,), (AGENT_2,)]

    play(scenario)


# -- forms and views, without a database


def _department(**options: Any) -> store.DepartmentInfo:
    return store.DepartmentInfo(
        1,
        GUILD,
        "D" * 80,
        "x" * 100,
        "🎫",
        CHANNEL,
        frozenset(),
        frozenset(),
        True,
        load_options(options),
        None,
    )


def test_the_form_respects_the_limits_of_discord() -> None:
    department = _department(
        fields=[
            {"label": "L" * 45, "kind": "long", "description": "d" * 100},
            {"label": "a", "kind": "choice", "options": [str(n) for n in range(25)]},
            {"label": "b", "kind": "choices", "options": ["x", "y"], "required": False},
            {"label": "broken", "kind": "choice", "options": []},
        ]
    )
    custom_id, title, fields = views.form(department)
    assert len(custom_id) <= 100 and len(title) <= 45 and len(fields) == 4
    fields_after = _department(fields=[{"label": "other"}])
    assert views.form(fields_after)[0] != custom_id


def test_answers() -> None:
    department = _department(
        fields=[
            {"label": "a", "min_length": 3},
            {"label": "b", "kind": "choice", "options": ["x", "y"]},
            {"label": "c", "kind": "choices", "options": ["x", "y"], "required": False},
        ]
    )
    good = {"f0": "abc", "f1": ["x"], "f2": ["x", "y"]}
    assert _answers(department, good) == [["a", "abc"], ["b", "x"], ["c", "x, y"]]
    assert len(_answers(department, good | {"f2": []})) == 2
    for bad in (
        {"f0": "ab"},
        {"f0": " "},
        {"f1": ["z"]},
        {"f1": ["x", "y"]},
        {"f1": []},
    ):
        with pytest.raises(SupportError):
            _answers(department, good | bad)


def test_the_header_always_fits() -> None:
    department = _department(welcome="w" * 300)
    now = datetime.now(UTC)
    info = TicketInfo(
        1,
        GUILD,
        1,
        1,
        USER,
        "x",
        CHANNEL,
        5,
        6,
        "*" * 100,
        [["Q" * 45, "a" * 700]] * 4,
        Status.OPEN,
        store.Priority.NORMAL,
        AGENT,
        "x",
        [],
        now,
        now,
        None,
        None,
        None,
        None,
        False,
        False,
        None,
        department,
        {2**62 + n: "x" for n in range(20)},
    )

    def length(parts: Any) -> int:
        return sum(
            len(part.get("content", "")) + length(part.get("components", ()))
            for part in parts
        )

    assert length([part.to_dict() for part in views.header(info)]) <= 4000


def test_escaping() -> None:
    shown = views.reply("**a** <@1> [x](http://y)", "hello")
    assert "<@1>" not in shown and "[x](" not in shown


def test_options_survive_a_bad_value() -> None:
    options = load_options({"max_open": 5, "assign": "x", "unknown": 1})
    assert options.max_open == 5 and options.assign == "manual"
    assert load_options(None) == Options()
    assert not Field("a", "choice").is_usable
    assert is_emoji("🎫") and is_emoji("<:a_b:123456789012345678>")
    assert not is_emoji("abc") and not is_emoji("")


def test_turning_the_module_off_and_on(play: Any) -> None:
    async def scenario(world: World) -> None:
        switches = Switches()
        world.discord.switches.attach(switches)
        await world.load()
        info = await world.open()
        await world.settle()
        await world.desk._check_switches()
        assert not world.desk._behind and not world.desk._to_sync

        switches.off = {(GUILD, "Modules.Support")}
        await world.desk._check_switches()
        off = world.desk._off
        await store.update_ticket(info.id, stale=True)
        await sql(
            "UPDATE support_ticket SET status = 'resolved', response_due = now(), "
            "active_at = now() - interval '90 days'"
        )
        assert await store.stale_tickets() and not await store.stale_tickets(off)
        assert await store.inactive() and not await store.inactive(off)
        await sql("UPDATE support_ticket SET status = 'open'")
        assert not await store.overdue(off) and await store.overdue()
        world.thread(info).says(USER, "Is anybody there?")  # the bot does not copy it

        switches.off = set()
        await world.desk._check_switches()
        assert world.desk._to_sync == {GUILD} and world.desk._behind == {info.id}
        await world.settle()
        rows = await sql("SELECT content FROM support_message")
        assert ("Is anybody there?",) in [tuple(row) for row in rows]
        world.discord.switches.attach(None)

    play(scenario)


# -- languages


def _shown(data: Any) -> list[str]:
    """Every text that people see, also the ones of the buttons and the menus."""
    if isinstance(data, list):
        return [found for item in data for found in _shown(item)]
    if not isinstance(data, dict):
        return []
    found = [
        data[key]
        for key in ("content", "label", "placeholder", "description")
        if isinstance(data.get(key), str)
    ]
    return found + [item for value in data.values() for item in _shown(value)]


def _check_limits(data: Any) -> int:
    """Check what Discord allows. Returns the number of components."""
    if isinstance(data, list):
        return sum(map(_check_limits, data))
    if not isinstance(data, dict):
        return 0
    assert len(data.get("placeholder") or "") <= 150
    if data.get("type") == 2:
        assert len(data.get("label") or "") <= 80
    if data.get("type") == 18:
        assert len(data["label"]) <= 45 and len(data.get("description") or "") <= 100
    for option in data.get("options") or []:
        assert len(option["label"]) <= 100
    return ("type" in data) + sum(map(_check_limits, data.values()))


def _translator(locale: str | None) -> Any:
    """Without a language, every translation is marked, to find the texts that do not have one."""
    if locale is not None:
        return Translator(path=LOCALES, default_locale="en")
    return SimpleNamespace(translate_sync=lambda text, *_, **__: f"«{text}»")


class Person:
    """Someone who uses the commands and the buttons. Keeps everything that is answered."""

    def __init__(self, world: World, user_id: int, channel_id: int | None) -> None:
        self.seen: list[str] = []
        self.world = world
        self.guild_id, self.channel_id = GUILD, channel_id
        self.member = world.discord.members[user_id]
        self.user = self.member
        self.interaction = self
        self.message = None
        self.values: list[str] = []
        self.modal_values: dict[str, Any] = {}
        self.id = world.discord.new_id()

    async def defer(self, **_: Any) -> None: ...

    async def respond(self, *, components: Any, **_: Any) -> None:
        data = [part.to_dict() for part in components]
        assert _check_limits(data) <= 40
        self.seen += _shown(data)

    followup = respond

    async def send_modal(self, _: str, title: str, fields: Any) -> None:
        data = [field.to_dict() for field in fields]
        _check_limits(data)
        self.seen += _shown(data)

    async def use(self, listener: Any, *args: Any, **values: Any) -> None:
        """Like the bot does, which sets the language and explains the errors."""
        for name, value in values.items():
            setattr(self, name, value)
        bundle = TicketBundle(self.world.desk)
        with self.world.discord.use_locale(self.world.discord.locale):
            try:
                await listener.callback(bundle, self, *args)
            except SupportError as error:
                await TicketBundle.on_command_error.callback(bundle, self, error)
        await self.world.settle()


@pytest.mark.parametrize("locale", [None, *sorted(p.name for p in LOCALES.iterdir())])
def test_everything_is_translated(play: Any, locale: str | None) -> None:
    async def scenario(world: World) -> None:
        discord, bundle = world.discord, TicketBundle
        discord.locale = locale or "marked"
        discord.translator = _translator(locale)
        discord.threads |= discord.channels
        everything: list[str] = []

        def look_around() -> None:
            for thread in {**discord.threads, **discord.channels}.values():
                for message in thread.messages.values():
                    everything.append(message.content)
                    data = [p.to_dict() for p in message.kwargs.get("components", ())]
                    assert _check_limits(data) <= 40
                    everything.extend(_shown(data))

        await world.configure(
            notify_channel=STAFF_CHANNEL,
            notify=["new", "escalated", "urgent", "overdue", "closed"],
            targets={"normal": {"response": 5}},
            fields=[{"label": "0", "min_length": 3}],
        )
        user = Person(world, USER, None)
        await user.use(bundle.ticket.callback_command)
        await user.use(bundle.close_command)
        await user.use(bundle.team_command)
        await user.use(bundle.open, SALES)
        await user.use(bundle.open, 99)
        versions = {
            item.id: views.form_version(item.options)
            for item in await store.departments(GUILD)
        }
        form = versions[SALES]
        await user.use(bundle.on_form, SALES, "old")
        for answers in (
            {"subject": "1"},
            {"subject": "123"},
            {"subject": "123", "f0": "1"},
        ):
            await user.use(bundle.on_form, SALES, form, modal_values=answers)
        good = {"subject": "123", "f0": "123"}
        discord.channels[CHANNEL].permissions[ME] = rcrd.Permissions.VIEW_CHANNEL
        await user.use(bundle.on_form, SALES, form, modal_values=good)
        [(problem,)] = await sql("SELECT problem FROM support_department WHERE id = 1")
        assert problem == (
            f"I need these permissions in <#{CHANNEL}>: Read Message History, "
            "Create Private Threads, Send Messages in Threads, Manage Threads."
        )
        del discord.channels[CHANNEL].permissions[ME]
        discord.failures["create_thread"] = [error(403)]
        await user.use(bundle.on_form, SALES, form, modal_values=good)
        await user.use(bundle.on_form, SALES, form, modal_values=good)
        [(ticket_id,)] = await sql("SELECT id FROM support_ticket")
        info = await store.get(ticket_id)
        await user.use(bundle.ticket.callback_command)
        await user.use(bundle.manage, ticket_id)

        agent = Person(world, AGENT, info.thread_id)
        await agent.use(bundle.manage_command)
        for _ in range(2):
            await agent.use(bundle.claim, ticket_id)
        await agent.use(bundle.join, ticket_id)
        await agent.use(bundle.set_priority, ticket_id, values=["urgent"])
        await agent.use(bundle.set_status, ticket_id, values=["escalated"])
        for _ in range(2):
            await agent.use(bundle.people, ticket_id, values=[str(OTHER_AGENT)])
        other = discord.members[OTHER_AGENT]
        other.mention = f"<@{OTHER_AGENT}>"
        for command in (bundle.add_command, bundle.remove_command):
            await agent.use(command, other)
        await agent.use(bundle.transfer, ticket_id, values=[str(BILLING)])
        await agent.use(bundle.manage, ticket_id)
        admin = Person(world, ADMIN, info.thread_id)
        await admin.use(bundle.transfer, ticket_id, values=[str(SALES)])
        await admin.use(bundle.team_command)
        await admin.use(bundle.choose_team, values=[str(SALES)])
        await admin.use(bundle.set_team, SALES, values=[])
        assert await world.ask(AGENT, info, "reply", text="123") is None
        await sql(
            "UPDATE support_ticket SET response_due = now() - interval '1 second'"
        )
        await world.desk._tick()
        await agent.use(bundle.resolve, ticket_id)
        look_around()
        await user.use(bundle.unsolved, ticket_id)
        await user.use(bundle.close, ticket_id)
        await user.use(bundle.closing, ticket_id)
        look_around()
        # The dashboard translates what it reads, so it has to be in English.
        closed = "This ticket is closed. Reopen it first."
        assert await world.ask(AGENT, info, "claim") == closed
        await user.use(bundle.ticket.callback_command)
        await user.use(bundle.reopen, ticket_id)
        await sql(
            "INSERT INTO support_panel (id, guild_id, name, channel_id, title, color, departments, menu) "
            "VALUES (1, :g, 'x', :c, '1', 1, '{1,2}', true)",
            g=GUILD,
            c=CHANNEL,
        )
        await world.settle()
        look_around()

        everything += user.seen + agent.seen + admin.seen
        text_ = "\n".join(everything)
        assert "{" not in text_
        if locale is None:
            # Names, mentions, numbers and the commands are not translated.
            for item in everything:
                left = re.sub(r"«[^«»]*»|«[^»]*«[^»]*»[^»]*»", "", item)
                left = re.sub(r"<[^>]*>|user\\?\d+|Sales|Billing", "", left)
                assert not re.search(r"[A-Za-z]{2}", left), item
        else:
            for english in (
                "Your tickets",
                "The team",
                "Only the",
                "can see it",
                "Nobody",
                "Saved",
                "View Channel",
                "Read Message History",
                "Discord does not",
                "**resolved**",
            ):
                assert english not in text_

    play(scenario)


def test_every_error_has_its_translations() -> None:
    """What is saved is in English, and what is shown is in the language of the server."""
    missing = SupportError(
        "I need these permissions in {channel}: {permissions}.",
        channel="<#1>",
        permissions=["View Channel", "Manage Threads"],
    )
    whole = SupportError(
        "Tickets cannot be opened here right now. Tell the team of the server:\n> {problem}",
        problem=missing,
    )
    assert str(whole).endswith(
        "> I need these permissions in <#1>: View Channel, Manage Threads."
    )
    discord = Discord()
    discord.translator = _translator("es")
    with discord.use_locale("es"):
        assert whole.translated().endswith(
            "> Necesito estos permisos en <#1>: Ver canal, Gestionar hilos."
        )
        # The names of people can have braces.
        assert SupportError("{not a value}").translated() == "{not a value}"

"""
PikiBot Noncommercial License 1.1.0

(c) Copyright 2026-present, DA-344
"""

from __future__ import annotations

import asyncio
import json
import random
import re
from collections.abc import AsyncGenerator, Awaitable, Callable
from contextlib import asynccontextmanager
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
import rcrd
from fake_discord import error
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import create_async_engine
from test_client import Api, connected, user

from PikiBot.API import Database
from PikiBot.Core.i18n import Translator, answering
from PikiBot.Core.permissions import ELEVATED_PERMISSIONS
from PikiBot.Modules.Pikit.bundles.proposals import ProposalBundle
from PikiBot.Modules.Pikit.core import (
    guild_settings,
    outside,
    permissions,
    planner,
    runtime,
    state,
    store,
    views,
)
from PikiBot.Modules.Pikit.core.errors import ERRORS, PikitError
from PikiBot.Modules.Pikit.core.operations import (
    PLACE,
    CreateOperation,
    DeleteOperation,
    MoveOperation,
    Operation,
    SetOperation,
    dump,
    opposite,
    parse,
)
from PikiBot.Modules.Pikit.core.planner import Outcome
from PikiBot.Modules.Pikit.core.runtime import Pikit
from PikiBot.Modules.Pikit.core.state import Overwrite, Place

LOCALES = Path(runtime.__file__).parents[1] / "locales"
GUILD, OTHER_GUILD = 100, 101
CHAT, RULES, VOICE = 200, 201, 202
ME, OWNER, MOD, HELPER = 1, 2, 10, 11
MOD_ROLE, BOT_ROLE, HELPER_ROLE = 300, 301, 302
VIEW, CONNECT, MANAGE, MANAGE_GUILD = 1 << 10, 1 << 20, 1 << 4, 1 << 5


def rename(target: int, before: str, after: str, id: str = "op1") -> SetOperation:
    return SetOperation(id, "channel", target, "name", before, after)


# -- pure logic


def change(
    target: int,
    path: str,
    before: Any,
    after: Any,
    id: str = "op1",
    type: str = "channel",
) -> SetOperation:
    return SetOperation(id, type, target, path, before, after)


def tag(name: str, id: str | None = None, emoji: str = "") -> dict[str, Any]:
    return {"id": id, "name": name, "emoji": emoji, "locked": False}


def move(
    target: int,
    before: tuple[int | None, int | None],
    after: tuple[int | None, int | None],
    id: str = "op1",
    type: str = "channel",
) -> MoveOperation:
    """Each place has the category and what goes before."""
    return MoveOperation(id, type, target, Place(*before), Place(*after))


def outcome(operation: SetOperation, channel: state.Channel | None) -> Outcome:
    found = server()
    found = found.without_channel(operation.target)
    if channel is not None:
        found = found.with_channel(channel)
    return planner.compare(found, operation).outcome


def server(**overwrites: dict[int, state.Overwrite]) -> state.Server:
    channels = [
        state.Channel(CHAT, "chat", 0, None, 0, overwrites.get("chat", {})),
        state.Channel(VOICE, "Talk", 2, None, 0, overwrites.get("voice", {})),
    ]
    roles = [
        state.Role(GUILD, VIEW | CONNECT),
        state.Role(MOD_ROLE, MANAGE),
        state.Role(BOT_ROLE, 1 << 3),
        state.Role(HELPER_ROLE, 0),
    ]
    return state.Server(
        GUILD,
        OWNER,
        {role.id: role for role in roles},
        {channel.id: channel for channel in channels},
        state.Who(ME, frozenset({BOT_ROLE})),
    )


@pytest.mark.parametrize(
    ("current", "expected"),
    [("chat", Outcome.READY), ("talk", Outcome.DONE), ("lobby", Outcome.CONFLICT)],
)
def test_conflicts(current: str, expected: Outcome) -> None:
    channel = state.Channel(CHAT, current, 0)
    assert outcome(rename(CHAT, "chat", "talk"), channel) is expected


def test_conflicts_without_the_channel() -> None:
    operation = rename(CHAT, "chat", "talk")
    assert outcome(operation, None) is Outcome.GONE
    thread = state.Channel(CHAT, "chat", 11)
    assert outcome(operation, thread) is Outcome.GONE


def test_names_are_compared_like_discord_writes_them() -> None:
    operation = rename(CHAT, "chat", "My New  Chat")
    for kind, expected in ((0, Outcome.DONE), (2, Outcome.CONFLICT)):
        channel = state.Channel(CHAT, "my-new-chat", kind)
        assert outcome(operation, channel) is expected
    # Outside of text channels, capital letters matter.
    voice = state.Channel(VOICE, "talk", 2)
    assert outcome(rename(VOICE, "Talk", "x"), voice) is Outcome.CONFLICT


def test_a_value_that_has_to_stay() -> None:
    operation = rename(CHAT, "chat", "chat")
    for name, expected in (("chat", Outcome.DONE), ("other", Outcome.CONFLICT)):
        channel = state.Channel(CHAT, name, 0)
        assert outcome(operation, channel) is expected


def test_permissions() -> None:
    mod, helper = state.Who(MOD, frozenset({MOD_ROLE})), state.Who(HELPER)
    deny = {MOD_ROLE: state.Overwrite(0, MANAGE)}
    hidden = {GUILD: state.Overwrite(0, VIEW)}
    for who, overwrites, expected in (
        (state.Who(OWNER), hidden, True),
        (mod, {}, True),
        (helper, {}, False),
        (mod, deny, False),
        (mod, {**deny, MOD: state.Overwrite(MANAGE, 0)}, True),
        (helper, {HELPER: state.Overwrite(MANAGE, 0)}, True),
        (mod, hidden, False),
        # An administrator ignores the channel.
        (state.Who(HELPER, frozenset({BOT_ROLE})), hidden, True),
        (state.Who(MOD, frozenset({MOD_ROLE}), timed_out=True), {}, False),
        # Of two roles of the channel, the one that allows it wins.
        (
            state.Who(HELPER, frozenset({MOD_ROLE, HELPER_ROLE})),
            {**deny, HELPER_ROLE: state.Overwrite(MANAGE, 0)},
            True,
        ),
    ):
        found = server(chat=overwrites)
        assert found.can_edit(who, found.channels[CHAT]) is expected, (who, overwrites)
    # Discord also asks for Connect in voice channels.
    found = server(voice={GUILD: state.Overwrite(0, CONNECT)})
    assert not found.can_edit(mod, found.channels[VOICE])


def test_what_the_bot_cannot_change() -> None:
    base = server()
    weak = state.Server(
        base.id, base.owner_id, base.roles, base.channels, state.Who(ME)
    )
    checks = planner.check(weak, [rename(CHAT, "chat", "talk")])
    assert planner.problem(checks) == "locked"


def test_operations_survive_being_saved() -> None:
    operations = [rename(CHAT, "chat", "talk"), rename(VOICE, "Talk", "Zoo", "op2")]
    assert parse(json.loads(json.dumps(dump(operations)))) == operations


@pytest.mark.parametrize(
    "changes",
    [
        {"action": "delete"},
        {"type": "guild"},
        {"path": "permission_overwrites"},
        {"path": "permissions.kick_members"},
        {"path": None},
        {"action": "move"},
        {"target": 200},
        {"target": "200/../1"},
        {"target": "99999999999999999999"},
        {"to": ""},
        {"to": "   "},
        {"to": "a" * 101},
        {"to": "a\nb"},
        {"to": None},
        {"id": "x"},
        {"extra": 1},
    ],
)
def test_invalid_operations(changes: dict[str, Any]) -> None:
    [data] = dump([rename(CHAT, "chat", "talk")])
    with pytest.raises(PikitError):
        parse([data | changes])


def test_too_many_or_repeated_operations() -> None:
    one = rename(CHAT, "chat", "talk")
    many = [rename(200 + i, "a", "b", f"op{i + 1}") for i in range(101)]
    for bad in ([one, one], [one, rename(CHAT, "chat", "zoo", "op2")], many):
        with pytest.raises(PikitError):
            parse(dump(bad))
    assert len(parse(dump(many[:100]))) == 100
    with pytest.raises(PikitError):
        parse(dump([one]), 2)


def test_opposite() -> None:
    changes = [
        ("channel", 1, "name", "a", "b"),
        ("channel", 2, "name", "x", "y"),
        ("channel", 1, "name", "b", "c"),
        ("channel", 2, "name", "y", "x"),
    ]
    assert opposite(changes) == [rename(1, "c", "a")]


def test_the_permissions_are_the_ones_of_discord() -> None:
    found = {item.name.lower(): item.value for item in rcrd.Permissions}
    assert found == permissions.PERMISSIONS
    elevated = sum(permissions.PERMISSIONS[name] for name in permissions.ELEVATED)
    assert elevated == int(ELEVATED_PERMISSIONS)


KICK, BAN, SEND, ROLES = 1 << 1, 1 << 2, 1 << 11, 1 << 28
ADMIN = 1 << 3
CATEGORY, OTHER_CATEGORY, NEWS, LOBBY = 210, 211, 203, 204


def full(**changes: Any) -> state.Server:
    """A server with categories and roles of every kind.

    From the highest one, the roles are the one of the bot, the one of the moderators, the one of the
    helpers and @everyone.
    """
    roles = [
        state.Role(GUILD, VIEW | CONNECT | SEND, "@everyone", 0),
        state.Role(HELPER_ROLE, 0, "Helper", 1, settings={"colors": "#112233"}),
        state.Role(MOD_ROLE, MANAGE | ROLES | KICK, "Mod", 2),
        state.Role(BOT_ROLE, MANAGE | ROLES | KICK | BAN, "Bot", 3),
    ]
    overwrites = {
        GUILD: Overwrite(0, SEND),
        MOD_ROLE: Overwrite(SEND, 0),
        HELPER: Overwrite(SEND, 0, is_member=True),
    }
    settings = {"topic": "Hello", "nsfw": False, "slowmode": 5}
    channels = [
        state.Channel(CATEGORY, "One", 4, None, 0),
        state.Channel(OTHER_CATEGORY, "Two", 4, None, 1),
        state.Channel(CHAT, "chat", 0, CATEGORY, 0, overwrites, settings),
        state.Channel(RULES, "rules", 0, CATEGORY, 1),
        state.Channel(NEWS, "news", 5, CATEGORY, 2),
        state.Channel(VOICE, "Talk", 2, CATEGORY, 0, {}, {"bitrate": 64000}),
        state.Channel(LOBBY, "lobby", 0, OTHER_CATEGORY, 0),
    ]
    found = state.Server(
        GUILD,
        OWNER,
        {role.id: role for role in roles},
        {channel.id: channel for channel in channels},
        state.Who(ME, frozenset({BOT_ROLE})),
    )
    return replace(found, **changes)


MODERATOR = state.Who(MOD, frozenset({MOD_ROLE}))


@pytest.mark.parametrize(
    ("type", "target", "path", "current", "other", "third"),
    [
        ("channel", CHAT, "topic", "Hello", "Bye", ""),
        ("channel", CHAT, "slowmode", 5, 0, 10),
        ("channel", CHAT, f"overwrites.{GUILD}.send_messages", "deny", "allow", "inherit"),
        ("channel", CHAT, f"overwrites.{HELPER}.send_messages", "allow", "deny", "inherit"),
        ("channel", RULES, f"overwrites.{MOD_ROLE}.view_channel", "inherit", "allow", "deny"),
        ("role", HELPER_ROLE, "name", "Helper", "Guide", "Friend"),
        ("role", HELPER_ROLE, "colors", "#112233", "#445566", ""),
    ],
)  # fmt: skip
def test_conflicts_of_every_kind(
    type: str, target: int, path: str, current: Any, other: Any, third: Any
) -> None:
    for before, after, expected in (
        (current, other, Outcome.READY),
        (other, current, Outcome.DONE),
        (current, current, Outcome.DONE),
        (other, third, Outcome.CONFLICT),
        (other, other, Outcome.CONFLICT),
    ):
        operation = change(target, path, before, after, type=type)
        assert planner.check(full(), [operation])["op1"] == planner.Check(
            expected, current
        )
        assert parse(json.loads(json.dumps(dump([operation])))) == [operation]


def test_conflicts_of_a_flag() -> None:
    path = "permissions.kick_members"
    for before, after, expected in (
        (False, True, Outcome.READY),
        (True, False, Outcome.DONE),
        (False, False, Outcome.DONE),
        (True, True, Outcome.CONFLICT),
    ):
        operation = change(HELPER_ROLE, path, before, after, type="role")
        assert planner.check(full(), [operation])["op1"].outcome is expected


def test_what_is_not_there() -> None:
    for operation in (
        change(999, "topic", "", "x"),
        change(999, "hoist", False, True, type="role"),
        change(VOICE, "topic", "", "x"),
        change(CHAT, "overwrites.999.speak", "inherit", "allow"),
        # A member cannot be added from here.
        change(RULES, f"overwrites.{HELPER}.speak", "inherit", "allow"),
        move(999, (None, None), (CATEGORY, None)),
        move(CHAT, (CATEGORY, None), (999, None)),
        move(CHAT, (CATEGORY, None), (RULES, None)),
        move(GUILD, (None, HELPER_ROLE), (None, None), type="role"),
    ):
        assert planner.check(full(), [operation])["op1"].outcome is Outcome.GONE


@pytest.mark.parametrize(
    "operation",
    [
        change(CHAT, "slowmode", 0, True),
        change(CHAT, "slowmode", 0, 21601),
        change(CHAT, "topic", "", "a" * 4097),
        change(CHAT, "topic", "", None),
        change(CHAT, "nsfw", False, 1),
        change(CHAT, "archive_after", 60, 61),
        change(CHAT, "video_quality", 1, True),
        change(CHAT, "parent_id", None, "1"),
        change(CHAT, "overwrites.300.send_messages", "inherit", True),
        change(CHAT, "overwrites.300.kick_members", "inherit", "allow"),
        change(CHAT, "overwrites.x.send_messages", "inherit", "allow"),
        change(CHAT, "overwrites.300", "inherit", "allow"),
        change(MOD_ROLE, "permissions.everything", False, True, type="role"),
        change(MOD_ROLE, "permissions.speak", False, "allow", type="role"),
        change(MOD_ROLE, "colors", "", "red", type="role"),
        change(MOD_ROLE, "icon", "", "abc", type="role"),
        change(MOD_ROLE, "icon", "", "123456789012345678", type="role"),
        change(CHAT, "kind", 0, 2),
        change(CHAT, "region", None, "a b"),
        change(CHAT, "reaction", "", "ok"),
        change(CHAT, "tags", [], [{"name": "x"}]),
        change(CHAT, "tags", [], [tag("a" * 21)]),
        change(CHAT, "tags", [], [tag("a")] * 21),
        change(MOD_ROLE, "topic", "", "x", type="role"),
        move(CHAT, (None, None), (None, CHAT)),
        move(MOD_ROLE, (None, None), (CATEGORY, None), type="role"),
    ],
)
def test_invalid_values(operation: Operation) -> None:
    with pytest.raises(PikitError):
        parse(dump([operation]))


# -- order


def test_moving() -> None:
    base = full()
    for before, after, expected in (
        ((CATEGORY, None), (CATEGORY, NEWS), Outcome.READY),
        ((CATEGORY, None), (OTHER_CATEGORY, LOBBY), Outcome.READY),
        ((CATEGORY, None), (None, None), Outcome.READY),
        ((OTHER_CATEGORY, None), (CATEGORY, None), Outcome.DONE),
        # Someone else took it to another category.
        ((OTHER_CATEGORY, None), (None, None), Outcome.CONFLICT),
        # What went before it is not there, or is not in the same list.
        ((CATEGORY, None), (OTHER_CATEGORY, RULES), Outcome.CONFLICT),
        ((CATEGORY, None), (CATEGORY, VOICE), Outcome.CONFLICT),
        ((CATEGORY, None), (CATEGORY, 999), Outcome.CONFLICT),
        # What there was before it does not matter, as it changes with anything else.
        ((CATEGORY, 999), (CATEGORY, RULES), Outcome.READY),
    ):
        found = planner.check(base, [move(CHAT, before, after)])["op1"]
        assert found == planner.Check(expected, Place(CATEGORY, None)), (before, after)
    inside = move(CATEGORY, (None, None), (OTHER_CATEGORY, None))
    assert planner.check(base, [inside])["op1"].outcome is Outcome.CONFLICT


def arrange(base: state.Server, wanted: dict[Any, list[int]]) -> list[Operation]:
    """The moves to leave the channels in an order, like the editor of the dashboard writes them."""
    found: list[Operation] = []
    current = {
        id: planner.place(base, "channel", id) for row in base.lanes().values() for id in row
    }  # fmt: skip
    for (_, parent), row in wanted.items():
        for index, id in enumerate(row):
            after = Place(parent, row[index - 1] if index else None)
            if after != current[id]:
                before = current[id]
                assert before is not None
                operation = MoveOperation(
                    f"op{len(found) + 1}", "channel", id, before, after
                )
                found.append(operation)
    return found


def renumbered(base: state.Server, operations: list[Operation]) -> state.Server:
    """What Discord does with the requests that the bot makes."""
    for item in operations:
        if isinstance(item, MoveOperation) and item.type == "channel":
            channel = replace(base.channels[item.target], parent_id=item.after.parent)
            base = base.with_channel(channel)
    for kind in ("channel", "role"):
        for id, number in planner.positions(
            base, kind, [item for item in operations if item.type == kind]
        ):
            if kind == "role":
                base = base.with_role(replace(base.roles[id], position=number))
            else:
                base = base.with_channel(replace(base.channels[id], position=number))
    return base


def test_any_order_can_be_made_and_undone() -> None:
    rng = random.Random(7)
    for _ in range(300):
        base = full()
        for id, channel in base.channels.items():
            # Discord has repeated numbers and gaps.
            number = rng.randrange(6)
            base = base.with_channel(replace(channel, position=number))
        old = base.lanes()
        wanted: dict[Any, list[int]] = {}
        ids = [*base.channels]
        rng.shuffle(ids)
        for id in ids:
            channel = base.channels[id]
            group, _ = channel.lane
            parent = rng.choice([None, CATEGORY, OTHER_CATEGORY])
            lane = (group, None if group == "category" else parent)
            wanted.setdefault(lane, []).append(id)
        operations = arrange(base, wanted)
        after = renumbered(base, operations)
        assert {k: v for k, v in after.lanes().items() if v} == wanted
        assert planner.simulate(base, operations).lanes() == after.lanes()
        assert all(
            item.outcome is Outcome.DONE
            for item in planner.check(after, operations).values()
        )
        changes = [
            (item.type, item.target, item.path, item.before, item.after)
            for item in operations
        ]
        rng.shuffle(changes)
        back = opposite(changes)
        assert parse(dump(back)) == back
        assert renumbered(after, back).lanes() == old


def test_order_of_the_roles() -> None:
    base = full(me=state.Who(OWNER))
    raised = move(HELPER_ROLE, (None, MOD_ROLE), (None, BOT_ROLE), type="role")
    assert planner.positions(base, "role", [raised]) == [
        (MOD_ROLE, 1),
        (HELPER_ROLE, 2),
    ]
    after = renumbered(base, [raised])
    assert after.ranking() == [BOT_ROLE, HELPER_ROLE, MOD_ROLE]
    assert planner.check(after, [raised])["op1"].outcome is Outcome.DONE
    # Only the numbers that change are sent.
    near = move(CHAT, (CATEGORY, None), (CATEGORY, RULES))
    assert planner.positions(base, "channel", [near]) == [(RULES, 0), (CHAT, 1)]


def test_roles_with_the_same_number() -> None:
    rng = random.Random(3)
    for _ in range(500):
        roles = {GUILD: state.Role(GUILD, 0)}
        for id in range(301, 307):
            roles[id] = state.Role(id, 0, position=rng.randrange(1, 5))
        base = full(roles=roles)
        order = base.ranking()
        target = rng.choice(order)
        rest = [id for id in order if id != target]
        index = rng.randrange(len(rest) + 1)
        before = planner.place(base, "role", target)
        after = Place(None, rest[index - 1] if index else None)
        assert before is not None
        operation = MoveOperation("op1", "role", target, before, after)
        found = renumbered(base, [operation])
        assert found.ranking() == [*rest[:index], target, *rest[index:]]


def test_one_request_for_each_target() -> None:
    operations = [
        change(CHAT, "topic", "", "x", "op1"),
        move(LOBBY, (OTHER_CATEGORY, None), (CATEGORY, None), "op2"),
        change(MOD_ROLE, "hoist", False, True, "op3", "role"),
        change(CHAT, "overwrites.300.speak", "inherit", "allow", "op4"),
        move(CHAT, (CATEGORY, None), (CATEGORY, RULES), "op5"),
        change(MOD_ROLE, "permissions.speak", False, True, "op6", "role"),
        move(HELPER_ROLE, (None, MOD_ROLE), (None, BOT_ROLE), "op7", "role"),
    ]
    assert [
        (batch.kind, batch.target, [item.id for item in batch.operations])
        for batch in planner.batches(operations)
    ] == [
        ("role", MOD_ROLE, ["op3", "op6"]),
        ("roles", None, ["op7"]),
        ("channel", CHAT, ["op1", "op4"]),
        ("channel", LOBBY, ["op2"]),
        ("channels", None, ["op2", "op5"]),
    ]


# -- who can do what


@pytest.mark.parametrize(
    ("operation", "expected"),
    [
        (change(HELPER_ROLE, "permissions.kick_members", False, True, type="role"), True),
        # Nobody can give, or take, what they do not have.
        (change(HELPER_ROLE, "permissions.ban_members", False, True, type="role"), False),
        (change(HELPER_ROLE, "permissions.ban_members", True, False, type="role"), False),
        (change(HELPER_ROLE, "permissions.administrator", False, True, type="role"), False),
        (change(GUILD, "permissions.kick_members", False, True, type="role"), True),
        (change(GUILD, "permissions.ban_members", False, True, type="role"), False),
        (change(GUILD, "name", "@everyone", "x", type="role"), False),
        (change(HELPER_ROLE, "name", "Helper", "x", type="role"), True),
        # Their own role, and the ones over it
        (change(MOD_ROLE, "name", "Mod", "x", type="role"), False),
        (change(MOD_ROLE, "permissions.kick_members", True, False, type="role"), False),
        (change(BOT_ROLE, "name", "Bot", "x", type="role"), False),
        (move(HELPER_ROLE, (None, MOD_ROLE), (None, MOD_ROLE), type="role"), True),
        (move(HELPER_ROLE, (None, MOD_ROLE), (None, BOT_ROLE), type="role"), False),
        (move(HELPER_ROLE, (None, MOD_ROLE), (None, None), type="role"), False),
        (move(MOD_ROLE, (None, BOT_ROLE), (None, HELPER_ROLE), type="role"), False),
        # The permissions of a channel
        (change(CHAT, f"overwrites.{HELPER_ROLE}.send_messages", "inherit", "allow"), True),
        (change(CHAT, f"overwrites.{GUILD}.send_messages", "deny", "inherit"), True),
        (change(CHAT, f"overwrites.{HELPER}.send_messages", "allow", "deny"), True),
        (change(CHAT, f"overwrites.{HELPER_ROLE}.manage_messages", "inherit", "allow"), False),
        (change(CHAT, f"overwrites.{HELPER_ROLE}.manage_roles", "inherit", "allow"), False),
        (change(CHAT, f"overwrites.{BOT_ROLE}.send_messages", "inherit", "deny"), False),
        (change(CHAT, "topic", "Hello", "x"), True),
        (move(CHAT, (CATEGORY, None), (OTHER_CATEGORY, None)), True),
    ],
)  # fmt: skip
def test_nobody_gets_more_than_they_have(operation: Operation, expected: bool) -> None:
    base = full()
    assert planner.allowed(base, MODERATOR, [operation]) is expected
    if (operation.target, operation.path) != (GUILD, "name"):
        assert planner.allowed(base, state.Who(OWNER), [operation])
    assert not planner.allowed(base, state.Who(HELPER), [operation])


def test_escalation_through_a_channel() -> None:
    base = full()
    # They can manage the permissions of a single channel, and nothing else.
    chat = base.channels[CHAT]
    given = Overwrite(ROLES | MANAGE, 0, is_member=True)
    base = base.with_channel(
        replace(chat, overwrites={**chat.overwrites, HELPER: given})
    )
    helper = state.Who(HELPER, frozenset({HELPER_ROLE}))
    for path, target, expected in (
        (f"overwrites.{GUILD}.view_channel", CHAT, True),
        (f"overwrites.{GUILD}.view_channel", RULES, False),
        (f"overwrites.{GUILD}.manage_messages", CHAT, False),
        (f"overwrites.{GUILD}.manage_roles", CHAT, False),
    ):
        operation = change(target, path, "inherit", "allow")
        assert planner.allowed(base, helper, [operation]) is expected, path
    # Nor can they put a channel in a category that they do not manage.
    out = move(CHAT, (CATEGORY, None), (OTHER_CATEGORY, None))
    assert not planner.allowed(base, helper, [out])


def test_managed_roles_are_locked() -> None:
    base = full()
    base = base.with_role(replace(base.roles[HELPER_ROLE], managed=True))
    operation = change(HELPER_ROLE, "name", "Helper", "x", type="role")
    assert planner.check(base, [operation])["op1"].outcome is Outcome.LOCKED
    assert not planner.allowed(base, state.Who(OWNER), [operation])


def test_locking_out() -> None:
    base = full()
    hide = change(CHAT, f"overwrites.{GUILD}.view_channel", "inherit", "deny")
    let_in = change(
        CHAT, f"overwrites.{MOD_ROLE}.view_channel", "inherit", "allow", "op2"
    )
    weaken = change(MOD_ROLE, "permissions.manage_roles", True, False, type="role")
    everyone = change(GUILD, "permissions.view_channel", True, False, type="role")
    for who, operations, expected in (
        (MODERATOR, [hide], True),
        (MODERATOR, [hide, let_in], False),
        (base.me, [hide, let_in], True),
        (MODERATOR, [weaken], True),
        (base.me, [weaken], False),
        # It changes what they see in every channel.
        (MODERATOR, [everyone], True),
        (state.Who(OWNER), [hide, weaken, everyone], False),
        # They could not do it before either.
        (state.Who(HELPER), [hide, everyone], False),
    ):
        assert planner.locks_out(base, who, operations) is expected, (who, operations)


def test_risk() -> None:
    base = full()
    for operation, expected in (
        (change(MOD_ROLE, "permissions.administrator", False, True, type="role"), "administrator"),
        (change(MOD_ROLE, "permissions.administrator", True, False, type="role"), None),
        (change(MOD_ROLE, "permissions.ban_members", False, True, type="role"), "sensitive"),
        (change(MOD_ROLE, "permissions.speak", False, True, type="role"), None),
        (change(CHAT, f"overwrites.{GUILD}.mention_everyone", "deny", "allow"), "sensitive"),
        (change(CHAT, f"overwrites.{GUILD}.mention_everyone", "deny", "inherit"), None),
        (change(CHAT, f"overwrites.{GUILD}.view_channel", "deny", "inherit"), "public"),
        (change(CHAT, f"overwrites.{MOD_ROLE}.view_channel", "deny", "inherit"), None),
        (change(CHAT, "topic", "", "x"), None),
    ):  # fmt: skip
        assert planner.risk(base, operation) == expected


def test_the_rest_of_the_permissions_are_kept() -> None:
    chat = full().channels[CHAT]
    speak = 1 << 21
    found = planner.with_overwrites(
        chat,
        [
            change(CHAT, f"overwrites.{GUILD}.speak", "inherit", "allow"),
            change(CHAT, f"overwrites.{MOD_ROLE}.send_messages", "allow", "inherit"),
            change(CHAT, f"overwrites.{HELPER}.send_messages", "allow", "inherit"),
        ],
    )
    assert found.overwrites == {
        GUILD: Overwrite(speak, SEND),
        # The empty one of a role is removed, but not the one of a member.
        HELPER: Overwrite(0, 0, is_member=True),
    }


# -- with a database


class Channel:
    def __init__(self, discord: Discord, id: int, name: str, kind: int) -> None:
        self.discord, self.id, self.name, self.kind = discord, id, name, kind
        self.parent_id, self.position = None, 0
        self.permission_overwrites: list[Any] = []
        self.flags = 0
        self.topic = self.nsfw = self.rate_limit_per_user = None
        self.default_thread_rate_limit_per_user = None
        self.default_auto_archive_duration = self.bitrate = self.user_limit = None
        self.video_quality_mode = self.default_sort_order = None
        self.default_forum_layout = self.rtc_region = None
        self.default_reaction_emoji: Any = None
        self.available_tags: list[Any] = []
        self.video_quality_mode = None

    def allow(self, id: int, allow: int, deny: int, *, member: bool = False) -> None:
        self.permission_overwrites.append(
            rcrd.PermissionOverwrite.from_dict(
                {
                    "id": str(id),
                    "type": int(member),
                    "allow": str(allow),
                    "deny": str(deny),
                }
            )
        )

    async def edit(self, *, reason: str, **sent: Any) -> Channel:
        await self.discord.happens("before_edit")
        self.discord.edits.append(
            (self.id, sent["name"] if [*sent] == ["name"] else sent, reason)
        )
        real = self.discord.channels[self.id]
        self.discord.write(real, sent)
        await self.discord.happens("after_edit")
        return real

    async def delete(self, *, reason: str) -> None:
        await self.discord.happens("before_delete")
        self.discord.edits.append((self.id, "deleted", reason))
        del self.discord.channels[self.id]
        for item in self.discord.channels.values():
            if item.parent_id == self.id:
                item.parent_id = None
        await self.discord.happens("after_delete")


class Role:
    def __init__(self, discord: Discord, id: int, granted: int, position: int):
        self.discord, self.id, self.permissions = discord, id, granted
        self.position, self.name = position, f"role{id}"
        self.managed = self.hoist = self.mentionable = False
        self.color = 0
        self.colors: Any = None
        self.unicode_emoji: str | None = None
        self.icon: Any = None

    async def edit(self, *, reason: str, **sent: Any) -> Role:
        await self.discord.happens("before_edit")
        self.discord.edits.append((self.id, sent, reason))
        for key, value in sent.items():
            if key == "colors":
                value = SimpleNamespace(**value)
            setattr(self, key, value)
        await self.discord.happens("after_edit")
        return self

    async def delete(self, *, reason: str) -> None:
        self.discord.edits.append((self.id, "deleted", reason))
        self.discord.roles.remove(self)
        for channel in self.discord.channels.values():
            channel.permission_overwrites = [
                item for item in channel.permission_overwrites if item.id != self.id
            ]


class Automod:
    """A rule of AutoMod, which is read like the ones of rcrd."""

    def __init__(self, discord: Discord, id: int, sent: dict[str, Any]) -> None:
        self.discord, self.id = discord, id
        self.enabled, self.exempt_roles, self.exempt_channels = True, [], []
        self.write(sent)

    def write(self, sent: dict[str, Any]) -> None:
        for key, value in sent.items():
            if key == "trigger_metadata":
                value = rcrd.AutoModerationTriggerMetadata.from_dict(value or {})
            if key == "actions":
                items: Any = value
                value = [rcrd.AutoModerationAction.from_dict(item) for item in items]
            setattr(self, key, value)

    async def edit(self, *, reason: str, **sent: Any) -> Automod:
        await self.discord.happens("before_edit")
        self.discord.edits.append((self.id, sent, reason))
        self.write(sent)
        await self.discord.happens("after_edit")
        return self

    async def delete(self, *, reason: str) -> None:
        self.discord.edits.append((self.id, "deleted", reason))
        self.discord.rules.remove(self)


class Discord:
    """A bot in a server, which remembers what was changed."""

    def __init__(self) -> None:
        self.http = self.cache = self
        self.is_cached = False
        self.dashboard_url = "https://example.com"
        self.user = SimpleNamespace(id=ME)
        self.switches = self
        self.off: set[int] = set()
        self.edits: list[tuple[int, Any, str]] = []
        self.premium_tier = 0
        # The language of every server, and what translates to it.
        self.locale = "en"
        self.translator: Any = None
        self.languages = SimpleNamespace(resolve=self._resolve)
        self.features: list[str] = []
        self.emojis: list[Any] = []
        self.rules_channel_id = self.public_updates_channel_id = None
        self.log: list[Any] = []
        self.last_id = 5000
        self.plans: dict[str, list[Any]] = {}
        self.channels = {
            id: Channel(self, id, name, kind)
            for id, name, kind in (
                (CHAT, "chat", 0),
                (RULES, "rules", 0),
                (VOICE, "Talk", 2),
            )
        }
        self.roles = [
            Role(self, id, granted, position)
            for position, (id, granted) in enumerate(
                (
                    (GUILD, VIEW | CONNECT),
                    (HELPER_ROLE, MANAGE_GUILD),
                    (MOD_ROLE, MANAGE | MANAGE_GUILD),
                    (BOT_ROLE, MANAGE),
                )
            )
        ]
        self.members = {
            ME: [BOT_ROLE],
            OWNER: [],
            MOD: [MOD_ROLE],
            HELPER: [HELPER_ROLE],
        }
        self.id, self.owner_id = GUILD, OWNER
        self.name, self.description = "Server", None
        self.verification_level = self.default_message_notifications = 0
        self.explicit_content_filter = self.system_channel_flags = 0
        self.afk_channel_id = self.system_channel_id = None
        self.safety_alerts_channel_id = None
        self.afk_timeout, self.preferred_locale = 300, "en-US"
        self.premium_progress_bar_enabled = False
        self.rules: list[Any] = []
        self.onboarding: Any = None

    async def _resolve(self, _: int) -> str:
        return self.locale

    def use_locale(self, locale: str | None) -> Any:
        bot: Any = self
        return answering(bot, locale)

    def translator_for(self, _: str) -> Any:
        return self.translator

    async def edit(self, *, reason: str, **sent: Any) -> Discord:
        await self.happens("before_edit")
        self.edits.append((GUILD, sent, reason))
        for key, value in sent.items():
            setattr(self, key, value)
        await self.happens("after_edit")
        return self

    async def fetch_auto_moderation_rules(self) -> list[Any]:
        return [*self.rules]

    async def fetch_auto_moderation_rule(self, id: int) -> Any:
        for rule in self.rules:
            if rule.id == id:
                return rule
        raise error(404, 10066)

    async def create_auto_moderation_rule(self, *, reason: str, **sent: Any) -> Any:
        await self.happens("before_create")
        self.last_id += 1
        made = Automod(self, self.last_id, sent)
        self.rules.append(made)
        action = rcrd.AuditLogAction.AUTO_MODERATION_RULE_CREATE
        self._created(action, made.id, reason)
        await self.happens("after_create")
        return made

    async def fetch_onboarding(self) -> Any:
        return rcrd.Onboarding.from_dict(self.onboarding)

    async def edit_onboarding(self, *, reason: str, **sent: Any) -> Any:
        self.edits.append((GUILD, sent, reason))
        for key, value in sent.items():
            if key == "default_channel_ids":
                value = [str(id) for id in value]
            if key == "prompts":
                prompts: Any = value
                for prompt in prompts:
                    for option in prompt["options"]:
                        option.setdefault("id", str(self.last_id))
                        self.last_id += 1
                        id, name = option.pop("emoji_id"), option.pop("emoji_name")
                        option.pop("emoji_animated")
                        option["emoji"] = {"id": id, "name": name, "animated": False}
            self.onboarding[key] = value
        return await self.fetch_onboarding()

    async def happens(self, moment: str) -> None:
        """Do what a test planned for this moment: fail, wait or change something."""
        if self.plans.get(moment):
            plan = self.plans[moment].pop(0)
            if isinstance(plan, BaseException):
                raise plan
            if plan is not None:
                await plan()

    def write(self, real: Channel, sent: dict[str, Any]) -> None:
        """Change a channel like Discord does."""
        for key, value in sent.items():
            if key == "name" and real.kind in (0, 5, 15, 16):
                value = value.lower().replace(" ", "-")
            if key == "permission_overwrites":
                value = [rcrd.PermissionOverwrite.from_dict(row) for row in sent[key]]
            if key == "available_tags":
                # Discord numbers the new ones.
                value = [
                    rcrd.ForumTag.from_dict({"id": str(900 + n), **tag})
                    for n, tag in enumerate(sent[key])
                ]
            if key == "default_reaction_emoji" and value is not None:
                value = rcrd.DefaultReaction.from_dict(sent[key])
            setattr(real, key, value)

    def _created(self, action: Any, id: int, reason: str) -> None:
        self.edits.append((id, "created", reason))
        entry = SimpleNamespace(target_id=id, reason=reason, action_type=action)
        self.log.insert(0, entry)

    async def create_channel(self, *, reason: str, **sent: Any) -> Channel:
        await self.happens("before_create")
        self.last_id += 1
        real = Channel(self, self.last_id, "", sent["kind"])
        real.position = max((c.position for c in self.channels.values()), default=0) + 1
        parent = self.channels.get(sent.get("parent_id") or 0)
        if parent is not None:
            real.permission_overwrites = [*parent.permission_overwrites]
        self.write(real, sent)
        self.channels[real.id] = real
        self._created(rcrd.AuditLogAction.CHANNEL_CREATE, real.id, reason)
        await self.happens("after_create")
        return real

    async def create_role(self, *, reason: str, **sent: Any) -> Role:
        await self.happens("before_create")
        self.last_id += 1
        real = Role(self, self.last_id, 0, 1)
        for key, value in sent.items():
            setattr(real, key, SimpleNamespace(**value) if key == "colors" else value)
        self.roles.append(real)
        self._created(rcrd.AuditLogAction.ROLE_CREATE, real.id, reason)
        await self.happens("after_create")
        return real

    async def fetch_audit_log(
        self, *, user_id: int, action_type: Any, limit: int
    ) -> Any:
        assert user_id == ME
        await self.happens("fetch_audit_log")
        found = [entry for entry in self.log if entry.action_type == action_type]
        return SimpleNamespace(entries=found[:limit])

    # the cache, where nothing is found unless a test wants it

    def guild(self, guild_id: int) -> Any:
        return self if self.is_cached else None

    def member(self, guild_id: int, user_id: int) -> Any:
        return self._member(user_id)

    def guild_channels(self, guild_id: int) -> list[Channel]:
        return [*self.channels.values()]

    # switches

    async def disabled_guilds(self, module: str) -> frozenset[int]:
        return frozenset(self.off)

    async def is_enabled(self, guild_id: int, module: str) -> bool:
        return guild_id not in self.off

    # HTTP

    async def fetch_guild(self, guild_id: int, *, with_counts: bool = True) -> Discord:
        await self.happens("fetch_guild")
        return self

    async def fetch_channels(self) -> list[Channel]:
        return [*self.channels.values()]

    async def fetch_channel(self, channel_id: int) -> Channel:
        await self.happens("fetch_channel")
        if channel_id not in self.channels:
            raise error(404, 10003)
        found = self.channels[channel_id]
        copy = Channel(self, found.id, found.name, found.kind)
        copy.__dict__.update(found.__dict__)
        return copy

    def role(self, role_id: int) -> Role:
        return next(role for role in self.roles if role.id == role_id)

    async def fetch_voice_regions(self) -> list[Any]:
        return [SimpleNamespace(id="brazil", name="Brazil", deprecated=False)]

    async def fetch_role(self, guild_id: int, role_id: int) -> Role:
        if all(role.id != role_id for role in self.roles):
            raise error(404, 10011)
        return self.role(role_id)

    async def edit_channel_positions(self, rows: list[Any], *, reason: str) -> None:
        await self.happens("before_edit")
        self.edits.append((0, rows, reason))
        for row in rows:
            self.channels[row["id"]].position = row["position"]
        await self.happens("after_edit")

    async def edit_role_positions(self, rows: list[Any], *, reason: str) -> None:
        await self.happens("before_edit")
        self.edits.append((0, rows, reason))
        for row in rows:
            self.role(row["id"]).position = row["position"]

    async def fetch_member(self, *ids: int) -> Any:
        user_id = ids[-1]
        if user_id not in self.members:
            raise error(404, 10007)
        return self._member(user_id)

    def _member(self, user_id: int) -> Any:
        return SimpleNamespace(
            id=user_id,
            roles=self.members[user_id],
            display_name=f"user{user_id}",
            communication_disabled_until=None,
        )


async def sql(query: str, **values: Any) -> list[Any]:
    async with Database.acquire() as session:
        result: Any = await session.execute(text(query), values)
        return [*result.all()] if result.returns_rows else []


async def propose(*operations: Operation, guild: int = GUILD, title: str = "") -> int:
    """Write a proposal like the dashboard does. Returns its ID."""
    [(proposal_id,)] = await sql(
        "INSERT INTO pikit_proposal (guild_id, author_id, author_name, title, operations) "
        "VALUES (:guild, :author, 'mod', :title, :operations) RETURNING id",
        guild=guild,
        author=MOD,
        title=title,
        operations=json.dumps(dump(operations)),
    )
    return proposal_id


class World:
    def __init__(self, discord: Discord) -> None:
        self.discord = discord
        self.pikit = self.boot()

    def boot(self) -> Any:
        bot: Any = self.discord
        return Pikit(bot)

    async def settle(self, *, wait: bool = False) -> None:
        """Do everything that is pending, like the loop does."""
        for _ in range(40):
            self.pikit._not_before.clear()
            if wait:
                await sql("UPDATE pikit_run SET retry_at = NULL")
            await self.pikit._check()
            if not self.pikit._jobs:
                return
            await asyncio.gather(*self.pikit._jobs.values())
        raise AssertionError("it never ends")

    async def crash(self) -> None:
        """The process dies, so it does not save anything else or release the lock."""
        [(token,)] = await sql("SELECT lock_token FROM pikit_guild WHERE id = 100")
        await self.pikit.stop()
        await sql(
            "UPDATE pikit_guild SET lock_token = :token, "
            "lock_until = now() + interval '1 hour' WHERE id = 100",
            token=token or "dead",
        )
        self.pikit = self.boot()

    async def ask(
        self,
        kind: str,
        proposal: int | None,
        actor: int = MOD,
        *,
        edit: int | None = 1,
        guild: int = GUILD,
        settle: bool = True,
        confirmed: bool = False,
        data: dict[str, Any] | None = None,
    ) -> str | None:
        """Ask for something from the dashboard. Returns the error."""
        [(request,)] = await sql(
            "INSERT INTO pikit_request (guild_id, proposal_id, actor_id, kind, edit, confirmed, data) "
            "VALUES (:guild, :proposal, :actor, :kind, :edit, :confirmed, CAST(:data AS jsonb)) RETURNING id",
            data=None if data is None else json.dumps(data),
            confirmed=confirmed,
            guild=guild,
            proposal=proposal,
            actor=actor,
            kind=kind,
            edit=edit,
        )
        if not settle:
            return None
        await self.settle()
        rows = await sql("SELECT error FROM pikit_request WHERE id = :i", i=request)
        return rows[0][0] if rows else None

    async def status(self, proposal: int) -> str:
        [(found,)] = await sql(
            "SELECT status FROM pikit_proposal WHERE id = :i", i=proposal
        )
        return found

    async def steps(self) -> list[tuple[str, str | None]]:
        rows = await sql(
            "SELECT status, error FROM pikit_step ORDER BY run_id, position"
        )
        return [(row[0], row[1]) for row in rows]

    async def history(self) -> list[tuple[int, Any, Any]]:
        rows = await sql(
            "SELECT target_id, before, after FROM pikit_history ORDER BY id"
        )
        return [(row[0], row[1], row[2]) for row in rows]


type Scenario = Callable[[World], Awaitable[None]]


@pytest.fixture
def play(database_url: str) -> Callable[[Scenario], None]:
    @asynccontextmanager
    async def world() -> AsyncGenerator[World]:
        await Database.connect(create_async_engine(database_url))
        try:
            await sql(
                "TRUNCATE pikit_guild, pikit_proposal, pikit_history, pikit_snapshot, "
                "pikit_settings, pikit_reviewer, pikit_baseline, pikit_template CASCADE"
            )
            found = World(Discord())
            yield found
            await found.pikit.stop()
        finally:
            await Database.close()

    def run(scenario: Scenario) -> None:
        async def main() -> None:
            async with asyncio.timeout(20), world() as found:
                await scenario(found)

        asyncio.run(main())

    return run


def test_apply_and_undo(play: Any) -> None:
    async def scenario(world: World) -> None:
        proposal = await propose(rename(CHAT, "chat", "My Chat"))
        assert await world.ask("apply", proposal) is None
        assert await world.status(proposal) == "applied"
        # Discord writes it in its own way, and that is what is saved.
        assert world.discord.channels[CHAT].name == "my-chat"
        [(run,)] = await sql("SELECT id FROM pikit_run")
        reason = f"Pikit #1 [{run}] op1 (user10)"
        assert world.discord.edits == [(CHAT, "My Chat", reason)]
        assert await world.steps() == [("done", None)]
        assert await world.history() == [(CHAT, "chat", "my-chat")]
        assert await sql("SELECT lock_token FROM pikit_guild") == [(None,)]

        for _ in range(2):  # twice is the same
            assert await world.ask("undo", proposal) is None
        [(undo, number, title, edit)] = await sql(
            "SELECT id, number, title, edit FROM pikit_proposal WHERE undoes_id = :i",
            i=proposal,
        )
        assert (number, title) == (2, "")
        assert world.discord.channels[CHAT].name == "my-chat"  # nothing happens yet
        assert await world.ask("apply", undo, edit=edit) is None
        assert world.discord.channels[CHAT].name == "chat"
        assert await world.status(undo) == "applied"

    play(scenario)


def test_renamed_meanwhile(play: Any) -> None:
    async def scenario(world: World) -> None:
        proposal = await propose(
            rename(RULES, "rules", "laws"), rename(CHAT, "chat", "talk", "op2")
        )
        world.discord.channels[CHAT].name = "lobby"
        assert await world.ask("apply", proposal) == "conflict"
        assert world.discord.edits == []
        assert await world.status(proposal) == "draft"
        [(plan,)] = await sql("SELECT plan FROM pikit_proposal")
        assert plan == {
            "edit": 1,
            "problem": "conflict",
            "operations": {
                "op1": {"state": "ready", "current": "rules", "risk": None},
                "op2": {"state": "conflict", "current": "lobby", "risk": None},
            },
            "names": {str(RULES): ["rules", 0], str(CHAT): ["lobby", 0]},
            "created": {},
        }
        del world.discord.channels[CHAT]
        assert await world.ask("apply", proposal) == "gone"

    play(scenario)


def test_renamed_while_applying(play: Any) -> None:
    async def scenario(world: World) -> None:
        proposal = await propose(
            rename(RULES, "rules", "laws"), rename(CHAT, "chat", "talk", "op2")
        )

        async def interfere() -> None:
            world.discord.channels[CHAT].name = "lobby"

        world.discord.plans["after_edit"] = [interfere]
        assert await world.ask("apply", proposal) is None
        assert await world.status(proposal) == "partial"
        assert world.discord.channels[CHAT].name == "lobby"
        assert await world.steps() == [("done", None), ("failed", "conflict")]
        # Only what was done is undone.
        assert await world.ask("undo", proposal) is None
        [(operations,)] = await sql(
            "SELECT operations FROM pikit_proposal WHERE number = 2"
        )
        assert parse(operations) == [rename(RULES, "laws", "rules")]
        # Trying again does the rest, without repeating anything.
        world.discord.channels[CHAT].name = "chat"
        assert await world.ask("apply", proposal) is None
        assert await world.status(proposal) == "applied"
        assert [edit[0] for edit in world.discord.edits] == [RULES, CHAT]

    play(scenario)


def test_who_can_apply(play: Any) -> None:
    async def scenario(world: World) -> None:
        proposal = await propose(rename(CHAT, "chat", "talk"))
        # They can manage the server, but not its channels.
        assert await world.ask("apply", proposal, HELPER) == "no_permission"
        assert await world.ask("apply", proposal, 999) == "not_member"
        world.discord.members[MOD] = []
        assert await world.ask("apply", proposal) == "no_permission"
        for kind in ("cancel", "undo"):
            assert await world.ask(kind, proposal) == "no_permission"
        assert world.discord.edits == []
        assert await world.ask("apply", proposal, OWNER) is None
        assert await world.status(proposal) == "applied"

    play(scenario)


def test_the_bot_needs_permission_too(play: Any) -> None:
    async def scenario(world: World) -> None:
        world.discord.members[ME] = []
        proposal = await propose(rename(CHAT, "chat", "talk"))
        assert await world.ask("apply", proposal) == "locked"
        await world.ask("check", None)
        [(data,)] = await sql("SELECT data FROM pikit_snapshot")
        assert {item["id"]: item["locked"] for item in data["channels"]} == {
            str(CHAT): True,
            str(RULES): True,
            str(VOICE): True,
        }

    play(scenario)


@pytest.mark.parametrize("moment", ["before_edit", "after_edit"])
def test_stopped_in_the_middle(play: Any, moment: str) -> None:
    async def scenario(world: World) -> None:
        proposal = await propose(
            rename(RULES, "rules", "laws"), rename(CHAT, "chat", "talk", "op2")
        )
        reached = asyncio.Event()

        async def hang() -> None:
            reached.set()
            await asyncio.Event().wait()

        world.discord.plans[moment] = [None, hang]
        await world.ask("apply", proposal, settle=False)
        while not reached.is_set():
            await world.pikit._check()
            await asyncio.sleep(0.01)
        assert await world.steps() == [("done", None), ("running", None)]
        await world.crash()

        # The lock is still there, so nobody else goes on until it expires.
        await world.pikit._check()
        await asyncio.gather(*world.pikit._jobs.values())
        assert await world.status(proposal) == "applying"
        await sql("UPDATE pikit_guild SET lock_until = now() - interval '1 second'")
        await world.settle()
        assert await world.status(proposal) == "applied"
        assert await world.steps() == [("done", None), ("done", None)]
        assert [edit[:2] for edit in world.discord.edits] == [
            (RULES, "laws"),
            (CHAT, "talk"),
        ]
        assert await world.history() == [
            (RULES, "rules", "laws"),
            (CHAT, "chat", "talk"),
        ]

    play(scenario)


def test_stopping_the_bot_releases_the_lock(play: Any) -> None:
    async def scenario(world: World) -> None:
        proposal = await propose(rename(CHAT, "chat", "talk"))
        reached = asyncio.Event()

        async def hang() -> None:
            reached.set()
            await asyncio.Event().wait()

        world.discord.plans["before_edit"] = [hang]
        await world.ask("apply", proposal, settle=False)
        while not reached.is_set():
            await world.pikit._check()
            await asyncio.sleep(0.01)
        await world.pikit.stop()
        await asyncio.sleep(0.05)
        assert await sql("SELECT lock_token FROM pikit_guild") == [(None,)]
        # Someone lost the permission while the bot was off.
        world.discord.members[MOD] = []
        world.pikit = world.boot()
        await world.settle()
        assert world.discord.edits == []
        assert await sql("SELECT status, error FROM pikit_run") == [
            ("partial", "no_permission")
        ]
        assert await world.steps() == [("unknown", None)]

    play(scenario)


def test_discord_does_not_answer(play: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    async def scenario(world: World) -> None:
        monkeypatch.setattr(runtime, "_TIMEOUT", 0.2)
        proposal = await propose(rename(CHAT, "chat", "talk"))

        async def hang() -> None:
            await asyncio.sleep(5)

        # The first one never arrives, and the second one does, but its answer is lost.
        world.discord.plans["before_edit"] = [hang]
        world.discord.plans["after_edit"] = [rcrd.ConnectionFailed("lost")]
        assert await world.ask("apply", proposal) is None
        assert await world.status(proposal) == "applying"
        [(retry_at,)] = await sql("SELECT retry_at FROM pikit_run")
        assert retry_at is not None
        # Meanwhile, nothing else can be applied in the server.
        other = await propose(rename(RULES, "rules", "laws"))
        assert await world.ask("apply", other) == "busy"
        await world.settle(wait=True)
        await world.settle(wait=True)
        assert await world.status(proposal) == "applied"
        assert len(world.discord.edits) == 1
        assert await world.history() == [(CHAT, "chat", "talk")]

    play(scenario)


def test_it_does_not_try_forever(play: Any) -> None:
    async def scenario(world: World) -> None:
        proposal = await propose(rename(CHAT, "chat", "talk"))
        world.discord.plans["before_edit"] = [error(500)] * 2
        assert await world.ask("apply", proposal) is None
        await sql("UPDATE pikit_run SET started_at = now() - interval '2 hours'")
        await world.settle(wait=True)
        assert await world.status(proposal) == "partial"
        assert await world.steps() == [("unknown", None)]
        assert await sql("SELECT error FROM pikit_run") == [("unanswered",)]

    play(scenario)


def test_discord_rejects_it(play: Any) -> None:
    async def scenario(world: World) -> None:
        proposal = await propose(
            rename(CHAT, "chat", "talk"), rename(RULES, "rules", "laws", "op2")
        )
        world.discord.plans["before_edit"] = [error(400, 50035)]
        assert await world.ask("apply", proposal) is None
        assert await world.status(proposal) == "failed"
        assert await world.steps() == [("failed", "rejected"), ("pending", None)]
        assert await world.ask("undo", proposal) == "status"
        # It is still open, so it can be tried again.
        assert await world.ask("apply", proposal) is None
        assert await world.status(proposal) == "applied"
        # Nothing changed, so it is still the same version.
        assert await sql("SELECT count(*) FROM pikit_revision") == [(1,)]

    play(scenario)


def test_someone_changes_it_right_after(play: Any) -> None:
    async def scenario(world: World) -> None:
        proposal = await propose(
            rename(CHAT, "chat", "talk"), rename(RULES, "rules", "laws", "op2")
        )

        async def interfere() -> None:
            world.discord.channels[CHAT].name = "lobby"

        world.discord.plans["before_edit"] = [None, interfere]
        assert await world.ask("apply", proposal) is None
        assert await world.steps() == [("done", "changed_after"), ("done", None)]

    play(scenario)


def test_turned_off(play: Any) -> None:
    async def scenario(world: World) -> None:
        proposal = await propose(
            rename(CHAT, "chat", "talk"), rename(RULES, "rules", "laws", "op2")
        )

        async def turn_off() -> None:
            world.discord.off.add(GUILD)

        world.discord.plans["after_edit"] = [turn_off]
        assert await world.ask("apply", proposal) is None
        assert await world.status(proposal) == "partial"
        assert await world.steps() == [("done", None), ("pending", None)]
        assert await sql("SELECT error FROM pikit_run") == [("module_off",)]
        await world.ask("apply", proposal)
        assert await sql("SELECT status FROM pikit_request") == [("pending",)]
        world.discord.off.clear()
        await world.settle()
        assert await world.status(proposal) == "applied"

    play(scenario)


def test_what_does_not_match(play: Any) -> None:
    async def scenario(world: World) -> None:
        proposal = await propose(rename(CHAT, "chat", "talk"))
        assert await world.ask("apply", proposal, edit=2) == "edited"
        assert await world.ask("apply", proposal, guild=OTHER_GUILD) == "missing"
        assert await world.ask("nothing", proposal) == "invalid"
        assert await world.ask("apply", None) == "missing"
        assert await world.ask("cancel", proposal) is None
        assert await world.status(proposal) == "cancelled"
        for kind in ("apply", "undo", "cancel"):
            assert await world.ask(kind, proposal) == "status"
        assert await world.ask("apply", await propose()) == "empty"
        same = await propose(rename(CHAT, "lobby", "chat"))
        assert await world.ask("apply", same) == "nothing_left"
        await sql(
            'UPDATE pikit_proposal SET operations = \'[{"action": "ban"}]\' WHERE id = :i',
            i=same,
        )
        assert await world.ask("apply", same) == "invalid"
        assert world.discord.edits == []

    play(scenario)


def test_edited_after_the_check(play: Any) -> None:
    async def scenario(world: World) -> None:
        proposal = await propose(rename(CHAT, "chat", "talk"))
        await store.save_plan(proposal, 2, {"problem": None, "operations": {}})
        assert await sql("SELECT plan FROM pikit_proposal") == [(None,)]
        assert await world.ask("check", proposal, HELPER) is None
        [(plan,)] = await sql("SELECT plan FROM pikit_proposal")
        assert plan["problem"] is None and plan["edit"] == 1

    play(scenario)


def test_limits(play: Any) -> None:
    async def scenario(world: World) -> None:
        many = [rename(200 + i, "a", "b", f"op{i + 1}") for i in range(101)]
        with pytest.raises(IntegrityError):
            await propose(*many)
        with pytest.raises(IntegrityError):
            await sql(
                "INSERT INTO pikit_proposal (guild_id, author_id, author_name, operations) "
                "VALUES (100, 1, 'x', jsonb_build_array(repeat('x', 70000)))"
            )
        with pytest.raises(IntegrityError):
            await sql(
                "INSERT INTO pikit_proposal (guild_id, author_id, author_name, operations) "
                "VALUES (100, 1, 'x', '{}')"
            )
        done = await propose(rename(CHAT, "chat", "talk"))
        assert await world.ask("apply", done) is None
        first, *_ = [await propose() for _ in range(25)]
        with pytest.raises(IntegrityError, match="too many open"):
            await propose()
        assert await world.ask("undo", done) == "too_many"
        await propose(guild=OTHER_GUILD)
        assert await world.ask("cancel", first) is None
        await propose()
        # At the same time, the limit and the numbers are still right.
        await asyncio.gather(*(propose(guild=7) for _ in range(5)))
        rows = await sql("SELECT number FROM pikit_proposal WHERE guild_id = 7")
        assert sorted(row[0] for row in rows) == [1, 2, 3, 4, 5]

    play(scenario)


def test_one_lock(play: Any) -> None:
    async def scenario(world: World) -> None:
        assert await store.lock(GUILD, "a", 60)
        assert not await store.lock(GUILD, "b", 60)
        await store.unlock(GUILD, "b")
        assert not await store.lock(GUILD, "b", 60)
        await store.unlock(GUILD, "a")
        assert await store.lock(GUILD, "b", 60)

    play(scenario)


def test_a_bug_does_not_last_forever(play: Any) -> None:
    async def scenario(world: World) -> None:
        proposal = await propose(rename(CHAT, "chat", "talk"))
        world.discord.plans["before_edit"] = [KeyError("bug")] * 2
        await world.ask("apply", proposal, settle=False)
        await world.pikit._check()
        while not await sql("SELECT 1 FROM pikit_run"):
            await asyncio.sleep(0.01)
        await sql("UPDATE pikit_run SET started_at = now() - interval '2 hours'")
        await world.settle()
        assert await world.status(proposal) in ("partial", "failed")
        [(problem,)] = await sql("SELECT error FROM pikit_run")
        assert problem in ("failed", "unanswered")

    play(scenario)


def test_purge(play: Any) -> None:
    async def scenario(world: World) -> None:
        old = await propose(rename(CHAT, "chat", "talk"))
        assert await world.ask("apply", old) is None
        kept = await propose(rename(CHAT, "talk", "chat"))
        await sql("UPDATE pikit_proposal SET updated_at = now() - interval '2 years'")
        await sql("UPDATE pikit_snapshot SET taken_at = now() - interval '2 days'")
        await store.purge()
        assert await sql("SELECT id FROM pikit_proposal") == [(kept,)]
        assert await sql("SELECT count(*) FROM pikit_snapshot") == [(0,)]
        assert await sql("SELECT proposal_id FROM pikit_history") == [(None,)]

    play(scenario)


def test_the_loop(play: Any) -> None:
    async def scenario(world: World) -> None:
        proposal = await propose(rename(CHAT, "chat", "talk"))
        await world.ask("apply", proposal, settle=False)
        world.pikit.start()
        async with asyncio.timeout(10):
            while await world.status(proposal) != "applied":
                await asyncio.sleep(0.05)

    play(scenario)


def many(world: World) -> list[Operation]:
    """Changes of every kind, after preparing the server for them."""
    discord = world.discord
    for number, (id, name) in enumerate(((CATEGORY, "One"), (OTHER_CATEGORY, "Two"))):
        discord.channels[id] = Channel(discord, id, name, 4)
        discord.channels[id].position = number
    for number, id in enumerate((CHAT, RULES)):
        discord.channels[id].parent_id = CATEGORY
        discord.channels[id].position = number
    chat = discord.channels[CHAT]
    chat.topic, chat.flags = "Hello", 2
    chat.allow(MOD_ROLE, SEND, 0)
    chat.allow(HELPER, SEND, 0, member=True)
    discord.role(BOT_ROLE).permissions |= ROLES | KICK
    discord.role(MOD_ROLE).permissions |= ROLES | KICK
    return [
        change(CHAT, "topic", "Hello", "Bye", "op1"),
        change(CHAT, "slowmode", 0, 30, "op2"),
        change(CHAT, f"overwrites.{GUILD}.send_messages", "inherit", "deny", "op3"),
        change(CHAT, f"overwrites.{HELPER}.send_messages", "allow", "inherit", "op4"),
        change(HELPER_ROLE, "permissions.kick_members", False, True, "op5", "role"),
        change(HELPER_ROLE, "colors", "", "#ff0000", "op6", "role"),
        move(VOICE, (None, None), (OTHER_CATEGORY, None), "op7"),
        move(CHAT, (CATEGORY, None), (CATEGORY, RULES), "op8"),
        change(VOICE, "bitrate", 64000, 96000, "op9"),
    ]


def test_many_changes_with_few_requests(play: Any) -> None:
    async def scenario(world: World) -> None:
        discord = world.discord
        discord.role(GUILD).permissions |= SEND
        operations = many(world)
        proposal = await propose(*operations)
        assert await world.ask("apply", proposal) is None
        assert await world.steps() == [("done", None)] * 9
        # Nine changes: one for the role, two channels and the order.
        assert [edit[0] for edit in discord.edits] == [HELPER_ROLE, CHAT, VOICE, 0]
        assert discord.edits[2][1] == {"parent_id": OTHER_CATEGORY, "bitrate": 96000}
        assert discord.edits[1][2].endswith("] op1, op2, op3, op4 (user10)")
        helper, chat = discord.role(HELPER_ROLE), discord.channels[CHAT]
        assert helper.permissions == MANAGE_GUILD | KICK
        assert (chat.topic, chat.rate_limit_per_user, chat.position) == ("Bye", 30, 1)
        assert chat.flags == 2 and "nsfw" not in discord.edits[1][1]
        assert {
            item.id: (int(item.allow), int(item.deny), int(item.kind))
            for item in chat.permission_overwrites
        } == {MOD_ROLE: (SEND, 0, 0), HELPER: (0, 0, 1), GUILD: (0, SEND, 0)}
        [(names,)] = await sql(
            "SELECT names FROM pikit_history WHERE path LIKE 'overwrites.11.%'"
        )
        assert names[str(HELPER)] == ["user11", "member"]

        assert await world.ask("undo", proposal) is None
        [(undo,)] = await sql("SELECT id FROM pikit_proposal WHERE number = 2")
        assert await world.ask("apply", undo) is None
        assert (chat.topic, chat.rate_limit_per_user, chat.position) == ("Hello", 0, 0)
        assert helper.permissions == MANAGE_GUILD and helper.colors.primary_color == 0
        assert discord.channels[VOICE].parent_id is None
        assert {item.id: int(item.allow) for item in chat.permission_overwrites} == {
            MOD_ROLE: SEND,
            HELPER: SEND,
        }
        for item in await store.history(GUILD, 50):
            assert "ID " not in str(views.history([item], None)[0].to_dict())

    play(scenario)


@pytest.mark.parametrize("moment", ["before_edit", "after_edit"])
@pytest.mark.parametrize("request_number", [0, 1, 2, 3])
def test_stopped_in_any_request(play: Any, moment: str, request_number: int) -> None:
    async def scenario(world: World) -> None:
        discord = world.discord
        discord.role(GUILD).permissions |= SEND
        proposal = await propose(*many(world))
        reached = asyncio.Event()

        async def hang() -> None:
            reached.set()
            await asyncio.sleep(60)

        discord.plans[moment] = [None] * request_number + [hang]
        await world.ask("apply", proposal, settle=False)
        await world.pikit._check()
        while not reached.is_set():
            await world.pikit._check()
            await asyncio.sleep(0.01)
        await world.crash()
        await sql("UPDATE pikit_guild SET lock_until = now()")
        await world.settle()
        assert await world.status(proposal) == "applied"
        assert await world.steps() == [("done", None)] * 9
        assert len(await world.history()) == 9
        asked = [edit[0] for edit in discord.edits]
        assert asked == [HELPER_ROLE, CHAT, VOICE, 0]
        chat, rules = discord.channels[CHAT], discord.channels[RULES]
        assert chat.position > rules.position

    play(scenario)


def test_settings_that_few_servers_have(play: Any) -> None:
    async def scenario(world: World) -> None:
        discord = world.discord
        discord.role(BOT_ROLE).permissions |= ROLES
        discord.role(MOD_ROLE).permissions |= ROLES
        forum = discord.channels[RULES]
        forum.kind = 15
        old = [tag("Bug", "71", "🐛"), tag("Idea", "72")]
        forum.available_tags = [
            rcrd.ForumTag.from_dict(
                {"id": "71", "name": "Bug", "moderated": False, "emoji_name": "🐛"}
            ),
            rcrd.ForumTag.from_dict({"id": "72", "name": "Idea", "moderated": False}),
        ]
        new = [old[1], tag("Question", emoji="123456789012345678")]
        gradient = change(HELPER_ROLE, "colors", "", "#ff0000,#00ff00", "op6", "role")
        operations = [
            change(RULES, "tags", old, new, "op1"),
            change(RULES, "reaction", "", "👍", "op2"),
            change(VOICE, "region", None, "brazil", "op3"),
            change(CHAT, "kind", 0, 5, "op4"),
            change(HELPER_ROLE, "icon", "", "🛠️", "op5", "role"),
            gradient,
        ]
        proposal = await propose(*operations)
        assert await world.ask("apply", proposal) == "unavailable"
        discord.features = ["NEWS", "ROLE_ICONS", "ENHANCED_ROLE_COLORS"]
        assert await world.ask("apply", proposal) is None
        assert await world.steps() == [("done", None)] * 6
        assert len(discord.edits) == 4
        assert (discord.channels[CHAT].kind, discord.channels[VOICE].rtc_region) == (
            5,
            "brazil",
        )
        [(_, sent, _)] = [edit for edit in discord.edits if edit[0] == RULES]
        assert [item.get("id") for item in sent["available_tags"]] == ["72", None]
        assert discord.role(HELPER_ROLE).unicode_emoji == "🛠️"

        # What is deleted cannot be created again with the same ID.
        assert await world.ask("undo", proposal) is None
        [(undo,)] = await sql("SELECT id FROM pikit_proposal WHERE number = 2")
        assert await world.ask("apply", undo) is None
        assert [item.name for item in forum.available_tags] == ["Bug", "Idea"]
        assert "id" not in discord.edits[-3][1].get("available_tags", [{}])[0]
        assert forum.default_reaction_emoji is None
        assert discord.role(HELPER_ROLE).unicode_emoji is None

    play(scenario)


def test_a_role_with_an_image() -> None:
    base = full()
    role = base.roles[HELPER_ROLE]
    base = base.with_role(replace(role, settings={"icon": "image"}))
    for before in ("image", ""):
        operation = change(HELPER_ROLE, "icon", before, "👍", type="role")
        found = planner.check(base, [operation])["op1"]
        assert found.outcome is Outcome.LOCKED


def test_what_has_to_stay_like_it_is(play: Any) -> None:
    async def scenario(world: World) -> None:
        # The bot could not give it, and nobody is asking it to.
        path = "permissions.ban_members"
        stays = change(HELPER_ROLE, path, False, False, type="role")
        assert await world.ask("apply", await propose(stays)) == "nothing_left"
        proposal = await propose(stays, rename(CHAT, "chat", "talk", "op2"))
        assert await world.ask("apply", proposal) is None
        assert await world.steps() == [("skipped", None), ("done", None)]
        assert len(await world.history()) == 1
        world.discord.role(HELPER_ROLE).permissions |= BAN
        proposal = await propose(stays, rename(CHAT, "talk", "chat", "op2"))
        assert await world.ask("apply", proposal) == "conflict"

    play(scenario)


def test_what_is_refused_before_changing_anything(play: Any) -> None:
    async def scenario(world: World) -> None:
        discord = world.discord
        many(world)
        administrator = change(
            HELPER_ROLE, "permissions.administrator", False, True, type="role"
        )
        ban = change(HELPER_ROLE, "permissions.ban_members", False, True, type="role")
        hide = change(CHAT, f"overwrites.{GUILD}.view_channel", "inherit", "deny")
        let_bot = change(
            CHAT, f"overwrites.{BOT_ROLE}.view_channel", "inherit", "allow", "op2"
        )
        loud = change(VOICE, "bitrate", 64000, 128000)
        for operations, expected in (
            ([hide], "locks_bot"),
            ([loud], "bitrate"),
            # The bot does not have it.
            ([ban], "locked"),
        ):
            proposal = await propose(*operations)
            assert await world.ask("apply", proposal) == expected
        discord.role(BOT_ROLE).permissions |= ADMIN
        assert await world.ask("apply", await propose(ban)) == "no_permission"
        assert await world.ask("apply", await propose(administrator)) == "no_permission"
        discord.role(MOD_ROLE).position = 9  # it is over the one of the bot
        assert await world.ask("apply", await propose(hide, let_bot)) == "locks_you"
        given = await propose(administrator)
        assert await world.ask("apply", given, OWNER) == "confirm"
        assert discord.edits == []
        [(plan,)] = await sql("SELECT plan FROM pikit_proposal WHERE id = :i", i=given)
        assert plan["operations"]["op1"]["risk"] == "administrator"
        assert await world.ask("apply", given, OWNER, confirmed=True) is None
        assert await world.status(given) == "applied"

    play(scenario)


def test_order_that_discord_ignores(play: Any) -> None:
    async def scenario(world: World) -> None:
        many(world)

        async def ignore(rows: list[Any], *, reason: str) -> None:
            world.discord.edits.append((0, rows, reason))

        world.discord.edit_channel_positions = ignore
        proposal = await propose(
            move(CHAT, (CATEGORY, None), (CATEGORY, RULES)),
        )
        assert await world.ask("apply", proposal) is None
        assert await world.steps() == [("unknown", "rejected")]
        assert await world.status(proposal) == "partial"

    play(scenario)


def test_changed_right_before_its_request(play: Any) -> None:
    async def scenario(world: World) -> None:
        operations = many(world)
        chat = world.discord.channels[CHAT]

        async def interfere() -> None:
            # Something that is not in the proposal, while the role is being changed.
            chat.allow(BOT_ROLE, SEND, 0)
            chat.nsfw = True

        world.discord.plans["after_edit"] = [interfere]
        world.discord.role(GUILD).permissions |= SEND
        assert await world.ask("apply", await propose(*operations)) is None
        assert chat.nsfw is True
        kept = {item.id for item in chat.permission_overwrites}
        assert BOT_ROLE in kept

    play(scenario)


def test_what_commands_show_of_each_change(play: Any) -> None:
    async def scenario(world: World) -> None:
        proposal = await propose(*many(world))
        assert await world.ask("check", proposal) is None
        found = await store.by_number(GUILD, 1)
        shown = views.proposal(found, None)[0].to_dict()["components"][0]["content"]
        for expected in (
            "topic, ~~Hello~~ → **Bye**",
            "Send Messages for **role100** ❌",
            "**role302**: Kick Members ✅",
            "🔊Talk: to **Two**, to the top",
            "#chat: after #rules",
            "sound quality, ~~64 kbps~~ → **96 kbps**",
        ):
            assert expected in shown, shown
        assert "ID " not in shown

    play(scenario)


class Server(Api):
    """The routes of a server with a channel."""

    def __init__(self) -> None:
        super().__init__()
        self.channel: dict[str, Any] = {
            "id": str(CHAT),
            "guild_id": str(GUILD),
            "type": 0,
            "name": "chat",
            "position": 0,
            "parent_id": None,
            "permission_overwrites": [
                {"id": str(GUILD), "type": 0, "allow": "0", "deny": str(VIEW)},
                {"id": str(MOD_ROLE), "type": 0, "allow": str(VIEW), "deny": "0"},
            ],
        }
        self.asked: list[tuple[str, str, Any]] = []
        self.made: dict[str, Any] = {}
        self.bot_roles = [str(MOD_ROLE)]
        self.rules: list[dict[str, Any]] = []
        self.guild: dict[str, Any] = {}
        self.onboarding: dict[str, Any] = {
            "guild_id": str(GUILD),
            "prompts": [],
            "default_channel_ids": [],
            "enabled": False,
            "mode": 0,
        }
        colors = {"primary_color": 0, "secondary_color": None, "tertiary_color": None}
        role = {
            "color": 0,
            "colors": colors,
            "hoist": False,
            "managed": False,
            "mentionable": False,
            "flags": 0,
        }
        self.roles: list[dict[str, Any]] = [
            {**role, "id": str(id), "name": "r", "position": n, "permissions": str(p)}
            for n, (id, p) in enumerate(((GUILD, VIEW), (MOD_ROLE, MANAGE)))
        ]

    def role(self, id: str) -> dict[str, Any]:
        return next(role for role in self.roles if role["id"] == id)

    def respond(self, method: str, path: str, body: Any) -> Any:
        roles = self.roles
        self.asked.append((method, path, body))
        if path == f"/guilds/{GUILD}/roles" and body and method != "post":
            for row in body:
                self.role(row["id"])["position"] = row["position"]
            return roles
        if path.startswith(f"/guilds/{GUILD}/roles/"):
            role = self.role(path.rpartition("/")[2])
            role.update(body or {})
            if method == "delete":
                self.roles.remove(role)
            return role
        if path == "/voice/regions":
            return [
                {
                    "id": "brazil",
                    "name": "Brazil",
                    "optimal": False,
                    "deprecated": False,
                    "custom": False,
                }
            ]
        if path == f"/guilds/{GUILD}/audit-logs":
            names = ("application_commands", "audit_log_entries", "integrations")
            names += ("auto_moderation_rules", "guild_scheduled_events", "threads")
            return {name: [] for name in (*names, "users", "webhooks")}
        if path == f"/guilds/{GUILD}/roles" and method == "post":
            self.roles.append({**self.roles[0], **body, "id": "901", "position": 1})
            return self.roles[-1]
        if path == f"/guilds/{GUILD}/channels" and method == "post":
            self.made = {"guild_id": str(GUILD), "position": 1, **body, "id": "900"}
            return self.made
        if path == "/channels/900":
            made = self.made | (body or {})
            self.made = {} if method == "delete" else made
            return made
        if path == f"/guilds/{GUILD}/channels" and body:
            return None
        if path == f"/channels/{CHAT}":
            self.channel |= body or {}
            return self.channel
        if path == f"/guilds/{GUILD}/channels":
            return [self.channel, *([self.made] if self.made else [])]
        rules = f"/guilds/{GUILD}/auto-moderation/rules"
        if path == rules:
            if method != "post":
                return self.rules
            ids = {"id": "950", "guild_id": str(GUILD), "creator_id": str(ME)}
            self.rules.append(
                {**ids, "exempt_roles": [], "exempt_channels": [], **body}
            )
            return self.rules[-1]
        if path.startswith(rules):
            [rule] = self.rules
            rule |= body or {}
            if method == "delete":
                self.rules = []
            return rule
        if path == f"/guilds/{GUILD}/onboarding":
            for prompt in (body or {}).get("prompts", ()):
                for number, option in enumerate(prompt["options"], 960):
                    option["id"] = str(number)
                    name = option.pop("emoji_name")
                    option["emoji"] = {"id": None, "name": name, "animated": False}
            self.onboarding |= body or {}
            return self.onboarding
        if path == f"/guilds/{GUILD}":
            self.guild |= body or {}
            return {
                "id": str(GUILD),
                "name": "g",
                "icon": None,
                "splash": None,
                "discovery_splash": None,
                "owner_id": str(OWNER),
                "afk_channel_id": None,
                "afk_timeout": 0,
                "verification_level": 0,
                "default_message_notifications": 0,
                "explicit_content_filter": 0,
                "roles": roles,
                "emojis": [],
                "features": [],
                "mfa_level": 0,
                "application_id": None,
                "system_channel_id": None,
                "system_channel_flags": 0,
                "rules_channel_id": None,
                "vanity_url_code": None,
                "description": None,
                "banner": None,
                "premium_tier": 0,
                "preferred_locale": "en-US",
                "public_updates_channel_id": None,
                "nsfw_level": 0,
                "premium_progress_bar_enabled": False,
                "safety_alerts_channel_id": None,
            } | self.guild
        if path.startswith(f"/guilds/{GUILD}/members/"):
            user_id = int(path.rpartition("/")[2])
            return {
                "user": user(user_id),
                "nick": None,
                "roles": self.bot_roles
                if user_id == ME
                else []
                if user_id == HELPER
                else [str(MOD_ROLE)],
                "joined_at": "2026-01-01T00:00:00+00:00",
                "deaf": False,
                "mute": False,
                "flags": 0,
            }
        return super().respond(method, path, body)


def test_with_the_real_client(play: Any) -> None:
    async def scenario(world: World) -> None:
        api = Server()
        async with connected(api) as (bot, _):
            # The user is only known after connecting to the gateway.
            wrapped: Any = SimpleNamespace(
                http=bot.http, user=SimpleNamespace(id=ME), switches=world.discord
            )
            world.pikit = Pikit(wrapped)
            proposal = await propose(rename(CHAT, "chat", "talk"))
            assert await world.ask("apply", proposal, HELPER) == "no_permission"
            assert api.channel["name"] == "chat"
            assert await world.ask("apply", proposal) is None
            assert await world.status(proposal) == "applied"
            assert api.channel["name"] == "talk"
            assert await world.steps() == [("done", None)]
            [(data,)] = await sql("SELECT data FROM pikit_snapshot")
            data["channels"][0].pop("digest")
            assert data["channels"][0] == {
                "id": str(CHAT),
                "name": "talk",
                "type": 0,
                "parent": None,
                "position": 0,
                "locked": False,
                "settings": {
                    "topic": "",
                    "nsfw": False,
                    "slowmode": 0,
                    "thread_slowmode": 0,
                    "archive_after": 1440,
                },
                "overwrites": {
                    str(GUILD): ["0", str(VIEW)],
                    str(MOD_ROLE): [str(VIEW), "0"],
                },
                "permissions": False,
            }

    play(scenario)


def test_creating_and_deleting_with_the_real_client(play: Any) -> None:
    async def scenario(world: World) -> None:
        api = Server()
        api.role(str(MOD_ROLE))["permissions"] = str(ADMIN)
        async with connected(api) as (bot, _):
            wrapped: Any = SimpleNamespace(
                http=bot.http, user=SimpleNamespace(id=ME), switches=world.discord
            )
            world.pikit = Pikit(wrapped)
            secret = f"overwrites.{GUILD}.view_channel"
            proposal = await propose(
                create(-1, "team", id="op1"),
                create(-2, "Talk", 2, "op2"),
                change(-2, secret, "inherit", "deny", "op3"),
                change(-2, "overwrites.new:1.view_channel", "inherit", "allow", "op4"),
                change(-2, "region", None, "brazil", "op5"),
                change(-1, "hoist", False, True, "op6", "role"),
            )
            assert await world.ask("apply", proposal) is None
            assert await world.steps() == [("done", None)] * 6
            entry = await world.pikit._look_for(
                GUILD,
                store.RunInfo(1, GUILD, 1, 1, MOD, "x", datetime.now(UTC), []),
                create(-1, "team"),
            )
            assert entry == 0
            await world.ask("undo", proposal)
            [(undo,)] = await sql("SELECT id FROM pikit_proposal WHERE number = 2")
            assert await world.ask("apply", undo, confirmed=True) is None
        made = [item for item in api.asked if item[0] not in ("get", "GET")]
        assert made == [
            (
                "post",
                f"/guilds/{GUILD}/roles",
                {"name": "team", "permissions": "0", "hoist": True},
            ),
            (
                "post",
                f"/guilds/{GUILD}/channels",
                {
                    "name": "Talk",
                    "type": 2,
                    "permission_overwrites": [
                        {"id": str(GUILD), "type": 0, "allow": "0", "deny": str(VIEW)},
                        {"id": "901", "type": 0, "allow": str(VIEW), "deny": "0"},
                    ],
                },
            ),
            ("patch", "/channels/900", {"rtc_region": "brazil"}),
            ("delete", "/channels/900", None),
            ("delete", f"/guilds/{GUILD}/roles/901", None),
        ]

    play(scenario)


def test_every_request_with_the_real_client(play: Any) -> None:
    async def scenario(world: World) -> None:
        api = Server()
        api.role(str(MOD_ROLE))["permissions"] = str(ADMIN)
        api.channel["permission_overwrites"].append(
            {"id": str(HELPER), "type": 1, "allow": str(SEND), "deny": "0"}
        )
        low, high = str(HELPER_ROLE), str(BOT_ROLE)
        for id, number in ((low, 1), (str(MOD_ROLE), 2), (high, 3)):
            if id != str(MOD_ROLE):
                api.roles.append({**api.roles[0], "id": id, "permissions": "0"})
            api.role(id)["position"] = number
        api.role(high)["permissions"] = str(ADMIN)
        api.bot_roles = [high]
        async with connected(api) as (bot, _):
            wrapped: Any = SimpleNamespace(
                http=bot.http, user=SimpleNamespace(id=ME), switches=world.discord
            )
            world.pikit = Pikit(wrapped)
            proposal = await propose(
                change(CHAT, "topic", "", "New", "op1"),
                change(CHAT, f"overwrites.{HELPER}.speak", "inherit", "deny", "op2"),
                change(HELPER_ROLE, "permissions.speak", False, True, "op3", "role"),
                change(HELPER_ROLE, "colors", "", "#0000ff", "op4", "role"),
                change(HELPER_ROLE, "hoist", False, True, "op5", "role"),
                move(HELPER_ROLE, (None, MOD_ROLE), (None, BOT_ROLE), "op6", "role"),
            )
            assert await world.ask("apply", proposal, OWNER) is None
        assert await world.steps() == [("done", None)] * 6
        changes = [item for item in api.asked if item[0] == "patch"]
        speak = 1 << 21
        assert changes == [
            (
                "patch",
                f"/guilds/{GUILD}/roles/{HELPER_ROLE}",
                {
                    "permissions": str(speak),
                    "colors": {
                        "primary_color": 255,
                        "secondary_color": None,
                        "tertiary_color": None,
                    },
                    "hoist": True,
                },
            ),
            (
                "patch",
                f"/guilds/{GUILD}/roles",
                [
                    {"id": str(MOD_ROLE), "position": 1},
                    {"id": str(HELPER_ROLE), "position": 2},
                ],
            ),
            (
                "patch",
                f"/channels/{CHAT}",
                {
                    "topic": "New",
                    "permission_overwrites": [
                        {"id": str(GUILD), "type": 0, "allow": "0", "deny": str(VIEW)},
                        {
                            "id": str(MOD_ROLE),
                            "type": 0,
                            "allow": str(VIEW),
                            "deny": "0",
                        },
                        {
                            "id": str(HELPER),
                            "type": 1,
                            "allow": str(SEND),
                            "deny": str(speak),
                        },
                    ],
                },
            ),
        ]

    play(scenario)


def test_what_commands_show(play: Any) -> None:
    async def scenario(world: World) -> None:
        proposal = await propose(rename(CHAT, "chat", "talk"), title="*Hi* <@1>")
        [found] = await store.open_proposals(GUILD)
        for parts in (
            views.proposals([found], "https://x"),
            views.proposal(found, None),
        ):
            shown = str([part.to_dict() for part in parts])
            assert "\\\\*Hi\\\\*" in shown and "<@1>" not in shown
        assert await world.ask("apply", proposal) is None
        [change] = await store.history(GUILD, 5)
        assert (change.number, change.after) == (1, "talk")
        assert "talk" in str(views.history([change], None)[0].to_dict())
        assert views.proposals([], None) and views.error("conflict")

    play(scenario)


# -- creating and deleting


def create(
    target: int, name: str, kind: int | None = None, id: str = "op1", **more: Any
) -> CreateOperation:
    type = "role" if kind is None else "channel"
    return CreateOperation(id, type, target, name, kind, **more)


def remove(server: state.Server, target: int, id: str = "op1") -> DeleteOperation:
    if target in server.roles:
        return DeleteOperation(id, "role", target, state.digest(server.roles[target]))
    digest = state.digest(server.channels[target])
    return DeleteOperation(id, "channel", target, digest)


def private() -> list[Operation]:
    """A category, a role, and a channel that only that role can see."""
    hidden = f"overwrites.{GUILD}.view_channel"
    return [
        create(-3, "staff chat", 0, "op1", parent=-1),
        create(-1, "Staff", 4, "op2"),
        create(-2, "Staff member", id="op3"),
        change(-2, "colors", "", "#ff0000", "op4", "role"),
        change(-2, "permissions.view_channel", False, True, "op5", "role"),
        change(-3, hidden, "inherit", "deny", "op6"),
        change(-3, "overwrites.new:2.view_channel", "inherit", "allow", "op7"),
        change(-3, f"overwrites.{BOT_ROLE}.view_channel", "inherit", "allow", "op8"),
        change(-3, "topic", "", "Only for us", "op9"),
        move(-1, (None, None), (None, None), "op10"),
    ]


def test_new_things_survive_being_saved() -> None:
    operations = private()
    assert parse(json.loads(json.dumps(dump(operations))), 1) == operations


@pytest.mark.parametrize(
    "operations",
    [
        [create(5, "a", 0)],
        [create(-1, "a", 0), create(-1, "b", 0, "op2")],
        [create(-1, "a", 0, parent=-2)],
        [create(-1, "a", 0, parent=-2), create(-2, "b", 0, "op2")],
        [create(-1, "a", 4, parent=CATEGORY)],
        [create(-1, "a", 1)],
        [create(-1, "", 0)],
        [change(-1, "topic", "", "x")],
        [create(-1, "a"), change(-1, "topic", "", "x", "op2")],
        [change(CHAT, "overwrites.new:1.connect", "inherit", "allow")],
        [DeleteOperation("op1", "channel", -1, "a" * 32)],
        [DeleteOperation("op1", "channel", CHAT, "x")],
        [
            DeleteOperation("op1", "channel", CHAT, "a" * 32),
            rename(CHAT, "a", "b", "op2"),
        ],
        [
            DeleteOperation("op1", "channel", CATEGORY, "a" * 32),
            create(-1, "a", 0, "op2", parent=CATEGORY),
        ],
        [
            DeleteOperation("op1", "role", HELPER_ROLE, "a" * 32),
            change(
                CHAT, f"overwrites.{HELPER_ROLE}.connect", "inherit", "allow", "op2"
            ),
        ],
    ],
)
def test_new_things_that_do_not_make_sense(operations: list[Operation]) -> None:
    with pytest.raises(PikitError):
        parse(dump(operations), 1)


def test_a_private_channel(play: Any) -> None:
    async def scenario(world: World) -> None:
        discord = world.discord
        for role_id in (BOT_ROLE, MOD_ROLE):
            discord.role(role_id).permissions |= ROLES
        proposal = await propose(*private())
        assert await world.ask("apply", proposal) is None
        assert await world.status(proposal) == "applied"
        # The category is already the first one.
        assert await world.steps() == [("done", None)] * 9 + [("skipped", None)]
        # One request for each thing, and it is private from the beginning.
        made = [edit for edit in discord.edits if edit[1] == "created"]
        assert len(made) == 3
        role, category, chat = (edit[0] for edit in made)
        channel = discord.channels[chat]
        assert (channel.parent_id, channel.name) == (category, "staff-chat")
        assert channel.topic == "Only for us"
        assert {item.id for item in channel.permission_overwrites} == {
            GUILD,
            role,
            BOT_ROLE,
        }
        assert discord.role(role).permissions == VIEW
        [(plan,)] = await sql("SELECT plan FROM pikit_proposal")
        assert plan["names"]["new:2"] == ["Staff member", "role"]

        assert await world.ask("undo", proposal) is None
        [(undo,)] = await sql("SELECT id FROM pikit_proposal WHERE number = 2")
        assert await world.ask("apply", undo, OWNER) == "confirm"
        assert await world.ask("apply", undo, OWNER, confirmed=True) is None
        assert not {category, chat} & {*discord.channels}
        assert all(item.id != role for item in discord.roles)

    play(scenario)


@pytest.mark.parametrize("moment", ["before_create", "after_create"])
@pytest.mark.parametrize("skipped", range(3))
def test_stopped_while_creating(
    play: Any, monkeypatch: pytest.MonkeyPatch, moment: str, skipped: int
) -> None:
    monkeypatch.setattr(runtime, "_LOOK_GAP", 0)

    async def scenario(world: World) -> None:
        discord = world.discord
        for role in (BOT_ROLE, MOD_ROLE):
            discord.role(role).permissions |= ROLES | MANAGE_GUILD
        reached = asyncio.Event()

        async def stop() -> None:
            reached.set()
            await asyncio.Event().wait()

        discord.plans[moment] = [None] * skipped + [stop]
        proposal = await propose(*private())
        await world.ask("apply", proposal, settle=False)
        work = asyncio.create_task(world.settle())
        await reached.wait()
        await world.crash()
        await asyncio.gather(work, return_exceptions=True)
        await sql("UPDATE pikit_guild SET lock_until = now()")
        await world.settle()
        if moment == "before_create":
            # Nobody knows if it arrived, so it is not done again by itself.
            assert await world.status(proposal) == "partial"
            [(error,)] = await sql("SELECT error FROM pikit_run")
            assert error == "unknown"
            assert await world.ask("apply", proposal) is None
        assert await world.status(proposal) == "applied"
        made = [edit for edit in discord.edits if edit[1] == "created"]
        assert len(made) == 3
        assert len(discord.channels) == 5
        rows = await sql("SELECT 1 FROM pikit_history WHERE path = 'create'")
        assert len(rows) == 3

        assert await world.ask("undo", proposal) is None
        [(undo,)] = await sql("SELECT id FROM pikit_proposal WHERE number = 2")
        assert await world.ask("apply", undo, OWNER, confirmed=True) is None
        assert len(discord.channels) == 3

    play(scenario)


def test_an_answer_that_was_lost(play: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(runtime, "_LOOK_GAP", 0)

    async def scenario(world: World) -> None:
        discord = world.discord
        discord.plans["after_create"] = [TimeoutError()]
        proposal = await propose(create(-1, "news", 0))
        await world.ask("apply", proposal, settle=False)
        await world.settle(wait=True)
        assert await world.status(proposal) == "applied"
        assert len(discord.channels) == 4

        # Without permission to read the audit log, nobody can tell.
        discord.plans["after_create"] = [TimeoutError()]
        denied = error(403, 50013)
        discord.plans["fetch_audit_log"] = [denied] * 4
        proposal = await propose(create(-1, "more", 0))
        await world.ask("apply", proposal, settle=False)
        await world.settle(wait=True)
        assert await world.status(proposal) == "partial"
        assert await world.ask("apply", proposal) == "unknown"
        assert len(discord.channels) == 5
        # Now it can, and it finds it.
        assert await world.ask("apply", proposal) == "nothing_left"
        assert len(discord.channels) == 5

    play(scenario)


def test_deleting_and_getting_it_back(play: Any) -> None:
    async def scenario(world: World) -> None:
        discord = world.discord
        for role in (BOT_ROLE, MOD_ROLE):
            discord.role(role).permissions |= ROLES | MANAGE_GUILD
        category = Channel(discord, 60, "Info", 4)
        discord.channels[60] = category
        for position, id in enumerate((CHAT, RULES)):
            discord.channels[id].parent_id, discord.channels[id].position = 60, position
        discord.channels[CHAT].topic = "Hello"
        discord.channels[CHAT].allow(HELPER_ROLE, VIEW, 0)
        discord.channels[RULES].allow(HELPER_ROLE, CONNECT, 0)
        world.pikit._names = {}
        now = await world.pikit.read(GUILD)
        operations = [
            remove(now, 60, "op1"),
            remove(now, CHAT, "op2"),
            remove(now, HELPER_ROLE, "op3"),
        ]
        discord.rules_channel_id = CHAT
        assert await world.ask("apply", await propose(*operations)) == "locked"
        discord.rules_channel_id = None
        proposal = await propose(*operations)
        assert await world.ask("apply", proposal) == "confirm"
        assert await world.ask("apply", proposal, confirmed=True) is None
        assert [edit[0] for edit in discord.edits] == [CHAT, 60, HELPER_ROLE]
        assert discord.channels[RULES].parent_id is None

        assert await world.ask("undo", proposal) is None
        [(undo,)] = await sql("SELECT id FROM pikit_proposal WHERE number = 3")
        assert await world.ask("apply", undo) is None
        found = {item.name: item for item in discord.channels.values()}
        chat, info = found["chat"], found["Info"]
        assert chat.topic == "Hello"
        assert chat.parent_id == discord.channels[RULES].parent_id == info.id
        assert chat.position < discord.channels[RULES].position
        [role] = [item for item in discord.roles if item.name == f"role{HELPER_ROLE}"]
        assert role.permissions == MANAGE_GUILD
        for item in (chat, discord.channels[RULES]):
            assert [found.id for found in item.permission_overwrites] == [role.id]

    play(scenario)


def test_deleting_what_changed(play: Any) -> None:
    async def scenario(world: World) -> None:
        now = await world.pikit.read(GUILD)
        proposal = await propose(remove(now, CHAT))
        world.discord.channels[CHAT].topic = "Important"
        assert await world.ask("apply", proposal, confirmed=True) == "conflict"
        del world.discord.channels[CHAT]
        assert await world.ask("apply", proposal, confirmed=True) == "nothing_left"
        # Someone else deletes it at the same time.
        proposal = await propose(remove(now, RULES))

        async def vanish() -> None:
            del world.discord.channels[RULES]
            raise error(404, 10003)

        world.discord.plans["before_delete"] = [vanish]
        assert await world.ask("apply", proposal, confirmed=True) is None
        assert await world.status(proposal) == "applied"

    play(scenario)


def test_the_limits_of_discord() -> None:
    base = full()
    category = base.channels[CATEGORY]
    crowd = {
        id: state.Channel(id, f"c{id}", 0, CATEGORY, id) for id in range(1000, 1050)
    }
    base = replace(
        base, channels={CATEGORY: category, **crowd, CHAT: base.channels[CHAT]}
    )
    new = create(-1, "one more", 0, parent=CATEGORY)
    assert planner.review(base, [new])[1] == "limit"
    # What is deleted goes away after creating the rest.
    assert planner.review(base, [new, remove(base, 1000, "op2")])[1] == "limit"
    assert planner.review(base, [create(-1, "one more", 0)])[1] is None
    roles = {id: state.Role(id, 0, "x", 1) for id in range(1000, 1300)}
    base = replace(base, roles={**base.roles, **roles})
    assert planner.review(base, [create(-1, "a role")])[1] == "limit"
    assert planner.review(base, [create(-1, "forum", 15)])[1] == "unavailable"


def test_nobody_creates_more_than_they_could() -> None:
    base = full()
    who = state.Who(9, frozenset({MOD_ROLE}))
    powers = base.roles[MOD_ROLE]

    def can(granted: int, *operations: Operation) -> bool:
        role = replace(powers, permissions=granted)
        return planner.allowed(base.with_role(role), who, operations)

    role = create(-1, "a role")
    assert can(ROLES, role) and not can(MANAGE, role)
    assert not can(
        ROLES, role, change(-1, "permissions.ban_members", False, True, "op2", "role")
    )
    chat = create(-1, "a channel", 0)
    assert can(MANAGE | VIEW, chat) and not can(ROLES, chat)
    assert not can(ROLES | VIEW, remove(base, CHAT))


# -- reviews


async def configure(**values: Any) -> None:
    names = ", ".join(["guild_id", *values])
    marks = ", ".join([f"{GUILD}", *(f":{name}" for name in values)])
    await sql("DELETE FROM pikit_settings")
    await sql(f"INSERT INTO pikit_settings ({names}) VALUES ({marks})", **values)


def test_approvals(play: Any) -> None:
    async def scenario(world: World) -> None:
        world.discord.members[HELPER] = [MOD_ROLE]
        proposal = await propose(rename(CHAT, "chat", "talk"))
        await configure(approvals=1)
        assert await world.ask("apply", proposal) == "needs_approval"
        assert await world.ask("approve", proposal, HELPER) == "status"
        assert await world.ask("review", proposal) is None
        assert await world.status(proposal) == "review"
        assert await world.ask("approve", proposal) == "own"
        assert await world.ask("approve", proposal, HELPER) is None
        # They stop being a reviewer, so what they said does not count anymore.
        world.discord.members[HELPER] = []
        assert await world.ask("apply", proposal) == "needs_approval"
        world.discord.members[HELPER] = [HELPER_ROLE]
        # A new version has no approvals, even if only one thing changed.
        await sql(
            "UPDATE pikit_proposal SET edit = 2, operations = :operations",
            operations=json.dumps(dump([rename(CHAT, "chat", "lounge")])),
        )
        assert await world.ask("apply", proposal, edit=2) == "needs_approval"
        assert await world.ask("approve", proposal, HELPER, edit=1) == "edited"
        assert await world.ask("approve", proposal, HELPER, edit=2) is None
        rows = await sql("SELECT number FROM pikit_revision ORDER BY number")
        assert rows == [(1,), (2,)]
        # The title is not a part of the version.
        await sql("UPDATE pikit_proposal SET edit = 3, title = 'New'")
        assert await world.ask("apply", proposal, edit=3) is None
        assert await world.status(proposal) == "applied"

    play(scenario)


def test_asking_for_changes(play: Any) -> None:
    async def scenario(world: World) -> None:
        proposal = await propose(rename(CHAT, "chat", "talk"))
        await configure(approvals=1, reviewer_roles=[HELPER_ROLE, 999])
        await world.ask("review", proposal)

        async def review(kind: str, actor: int, text: str = "") -> str | None:
            try:
                await world.pikit.act(kind, GUILD, proposal, actor, 1, {"text": text})
            except PikitError as error:
                return error.code
            return None

        world.discord.members[12] = [MOD_ROLE]
        assert await review("approve", 12) == "not_reviewer"
        assert await review("changes", HELPER) == "say_why"
        assert await review("changes", HELPER, "Another name") is None
        assert await review("approve", OWNER) is None
        assert await world.ask("apply", proposal) == "changes_asked"
        assert await review("approve", HELPER) is None
        rows = await sql("SELECT user_id, can_review FROM pikit_reviewer")
        assert set(rows) >= {(12, False), (HELPER, True), (OWNER, True)}
        # Somewhere else, the same button does nothing.
        with pytest.raises(PikitError, match="missing"):
            await world.pikit.act("approve", OTHER_GUILD, proposal, HELPER, 1)
        assert await world.ask("apply", proposal) is None

    play(scenario)


def test_a_server_is_never_stuck(play: Any) -> None:
    async def scenario(world: World) -> None:
        # Nobody has the role, and the one who proposes is the only one there.
        await configure(approvals=5, reviewer_roles=[999])
        proposal = await propose(rename(CHAT, "chat", "talk"))
        assert await world.ask("apply", proposal, OWNER) == "needs_approval"

        async def bypass(actor: int) -> str | None:
            [(request,)] = await sql(
                "INSERT INTO pikit_request (guild_id, proposal_id, actor_id, kind, edit, data) "
                "VALUES (:g, :p, :a, 'apply', 1, CAST(:d AS jsonb)) RETURNING id",
                g=GUILD,
                p=proposal,
                a=actor,
                d=json.dumps({"bypass": True}),
            )
            await world.settle()
            rows = await sql("SELECT error FROM pikit_request WHERE id = :i", i=request)
            return rows[0][0] if rows else None

        assert await bypass(MOD) == "needs_approval"
        assert await bypass(OWNER) is None
        assert await sql("SELECT bypassed FROM pikit_run") == [(True,)]

    play(scenario)


def test_sensitive_changes_need_an_approval(play: Any) -> None:
    async def scenario(world: World) -> None:
        for role in (BOT_ROLE, MOD_ROLE):
            world.discord.role(role).permissions |= ROLES | BAN
        await configure(sensitive=True)
        assert (
            await world.ask("apply", await propose(rename(CHAT, "chat", "a"))) is None
        )
        path = "permissions.ban_members"
        proposal = await propose(change(HELPER_ROLE, path, False, True, type="role"))
        assert await world.ask("apply", proposal) == "needs_approval"

    play(scenario)


def test_the_message_of_a_proposal(play: Any) -> None:
    async def scenario(world: World) -> None:
        sent: list[Any] = []

        async def send(bot: Any, notice: Any, parts: Any) -> int | None:
            sent.append((notice.message_id, json.dumps([p.to_dict() for p in parts])))
            return 777

        runtime_send, runtime.send = runtime.send, send
        try:

            async def settled() -> None:
                await sql(
                    "UPDATE pikit_proposal SET updated_at = now() - interval '6 s'"
                )
                await world.settle()

            await configure(channel_id=CHAT)
            await sql("UPDATE pikit_settings SET updated_at = now() - interval '1 day'")
            proposal = await propose(rename(CHAT, "chat", "talk"))
            await settled()
            assert sent == []  # nobody has asked for anything
            await world.ask("review", proposal)
            await settled()
            [(message, text)] = sent
            assert message is None and f"pk:approve:{proposal}:1" in text
            await settled()
            assert len(sent) == 1
            world.pikit = world.boot()  # it survives a restart
            await world.pikit.act("approve", GUILD, proposal, HELPER, 1)
            await settled()
            assert sent[-1][0] == 777 and "1 of 1 approvals" in sent[-1][1]
            await world.ask("apply", proposal)
            await settled()
            assert "pk:apply" not in sent[-1][1] and "Applied" in sent[-1][1]
            assert len(sent) == 3
        finally:
            runtime.send = runtime_send

    play(scenario)


# -- changes from outside


def test_differences() -> None:
    base = full()
    assert planner.differences(base, base) == []
    chat = base.channels[CHAT]
    after = base.with_channel(replace(chat, name="talk", settings={"topic": "x"}))
    old = base.with_channel(replace(chat, settings={"topic": ""}))
    found = {(d.path, d.before, d.after) for d in planner.differences(old, after)}
    assert found == {("name", chat.name, "talk"), ("topic", "", "x")}


def test_only_what_was_moved_is_said() -> None:
    generator = random.Random(4)
    for _ in range(300):
        ids = [*range(1000, 1012)]
        channels = {id: state.Channel(id, "c", 0, None, id) for id in ids}
        base = replace(full(), channels=channels)
        order = ids[:]
        moved = generator.sample(ids, generator.randint(0, 3))
        for id in moved:
            order.remove(id)
            order.insert(generator.randrange(len(order) + 1), id)
        after = replace(
            base,
            channels={
                id: replace(channels[id], position=n) for n, id in enumerate(order)
            },
        )
        found = planner.differences(base, after)
        assert len(found) <= len(moved)
        assert planner.differences(after, after) == []
        if order != ids:
            assert found


def test_the_state_survives_being_saved() -> None:
    base = full()
    data = json.loads(json.dumps(state.dump_server(base)))
    assert state.load_server(data, base) == base


def entry(user_id: int, action: Any, target: int, *keys: str, subject: int = 0) -> Any:
    return SimpleNamespace(
        guild_id=GUILD,
        user_id=user_id,
        target_id=target,
        action_type=action,
        changes=[SimpleNamespace(key=key) for key in keys],
        options=SimpleNamespace(id=subject or None),
    )


def test_what_changes_in_discord(play: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(outside, "_QUIET", 0)
    Action = rcrd.AuditLogAction

    async def scenario(world: World) -> None:
        discord = world.discord
        history = (
            "SELECT path, actor_id, actor_name, is_ours, batch FROM pikit_history "
            "WHERE NOT is_ours ORDER BY id"
        )
        world.pikit.outside.touched(GUILD)
        await world.settle()
        assert await sql(history) == []  # it did not know how it was

        proposal = await propose(rename(CHAT, "chat", "talk"))
        await world.ask("check", proposal)
        chat = discord.channels[CHAT]
        chat.name, chat.topic, chat.nsfw = "lounge", "Hi", True
        look = world.pikit.outside
        look.entry(entry(MOD, Action.CHANNEL_UPDATE, CHAT, "name", "topic"))
        look.entry(entry(HELPER, Action.CHANNEL_UPDATE, CHAT, "topic"))
        look.entry(entry(HELPER, Action.CHANNEL_UPDATE, RULES, "nsfw"))
        for _ in range(500):
            look.touched(GUILD)
        writes = []
        save = store.save_baseline

        async def count(*args: Any) -> None:
            writes.append(args)
            await save(*args)

        monkeypatch.setattr(store, "save_baseline", count)
        await world.settle()
        assert len(writes) == 1  # a burst is a single transaction
        rows = {row.path: row for row in await sql(history)}
        assert {row.batch for row in rows.values()} == {rows["name"].batch}
        assert (rows["name"].actor_id, rows["name"].actor_name) == (MOD, f"user{MOD}")
        # Two people changed it, and nobody knows who changed the last one.
        assert (rows["topic"].actor_id, rows["topic"].actor_name) == (None, "")
        assert rows["nsfw"].actor_id is None
        # The proposal about that channel says it, without anyone asking.
        [(plan,)] = await sql("SELECT plan FROM pikit_proposal")
        assert plan["problem"] == "conflict"

        # It can be undone from the history.
        [(request,)] = await sql(
            "INSERT INTO pikit_request (guild_id, actor_id, kind, data) "
            "VALUES (100, 10, 'restore', CAST(:d AS jsonb)) RETURNING id",
            d=json.dumps({"batch": rows["name"].batch}),
        )
        await world.settle()
        assert not await sql("SELECT 1 FROM pikit_request WHERE id = :i", i=request)
        [(undo,)] = await sql("SELECT id FROM pikit_proposal WHERE number = 2")
        assert await world.ask("apply", undo) is None
        assert (chat.name, chat.nsfw) == ("chat", False)
        # What Pikit did is in the history once.
        look.touched(GUILD)
        await world.settle()
        assert len(await sql(history)) == 3

    play(scenario)


def test_what_changes_while_applying(
    play: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(outside, "_QUIET", 0)

    async def scenario(world: World) -> None:
        discord = world.discord
        world.pikit.outside.touched(GUILD)
        await world.settle()

        async def meddle() -> None:
            discord.channels[RULES].topic = "New"

        discord.plans["before_edit"] = [meddle]
        await world.ask("apply", await propose(rename(CHAT, "chat", "talk")))
        rows = await sql(
            "SELECT path, target_id, is_ours FROM pikit_history ORDER BY id"
        )
        assert rows == [("name", CHAT, True), ("topic", RULES, False)]

        # Turned off, what happened before does not stay.
        await configure(history=False)
        discord.channels[RULES].topic = "Other"
        world.pikit.outside.touched(GUILD)
        await world.settle()
        assert await sql("SELECT 1 FROM pikit_baseline") == []
        assert len(await sql("SELECT 1 FROM pikit_history")) == 2
        await configure(keep_days=30)
        await sql("UPDATE pikit_history SET created_at = now() - interval '31 days'")
        await store.purge()
        assert await sql("SELECT 1 FROM pikit_history") == []

    play(scenario)


# -- the settings of the server, AutoMod and the onboarding

RULE = 400


def rule(kind: int = 1, id: int = RULE, **settings: Any) -> state.Rule:
    made = planner.new_rule(CreateOperation("op1", "rule", id, "Words", kind))
    return replace(made, settings={**made.settings, **settings})


def question(*roles: int, id: str | None = None, channels: Any = ()) -> dict[str, Any]:
    answer = {
        "id": id,
        "title": "Yes",
        "description": "",
        "emoji": "",
        "roles": [str(role) for role in roles],
        "channels": [str(channel) for channel in channels],
    }
    return {
        "id": id,
        "title": "Do you play?",
        "kind": 0,
        "single": True,
        "required": False,
        "shown": True,
        "answers": [answer],
    }


def community(**changes: Any) -> state.Server:
    """A server with every setting, where the moderators and the bot can manage it."""
    base = full(
        name="Server",
        features=frozenset({"COMMUNITY"}),
        settings={
            "verification": 1,
            "media_filter": 2,
            "rules_channel": str(RULES),
            "afk_channel": None,
            "welcome": True,
        },
        rules={RULE: rule(words=["bad"])},
        onboarding={
            "enabled": False,
            "advanced": False,
            "channels": [],
            "questions": [],
        },
    )
    for id in (MOD_ROLE, BOT_ROLE):
        role = base.roles[id]
        granted = role.permissions | MANAGE_GUILD | 1 << 40
        base = base.with_role(replace(role, permissions=granted))
    return replace(base, **changes)


def setting(path: str, before: Any, after: Any, id: str = "op1") -> SetOperation:
    return change(GUILD, path, before, after, id, "server")


def of_rule(path: str, before: Any, after: Any, id: str = "op1") -> SetOperation:
    return change(RULE, path, before, after, id, "rule")


def onboard(path: str, before: Any, after: Any, id: str = "op1") -> SetOperation:
    return change(GUILD, path, before, after, id, "onboarding")


@pytest.mark.parametrize(
    ("operation", "expected"),
    [
        (setting("name", "Server", "Club"), "ready"),
        (setting("name", "Old", "Club"), "conflict"),
        (setting("verification", 1, 3), "ready"),
        (setting("afk_channel", None, str(VOICE)), "ready"),
        (setting("afk_channel", None, "999"), "gone"),
        (setting("welcome", True, False), "ready"),
        (change(999, "name", "a1", "b1", type="server"), "gone"),
        (of_rule("words", ["bad"], ["bad", "worse"]), "ready"),
        (of_rule("words", ["other"], ["worse"]), "conflict"),
        (of_rule("exempt_roles", [], [str(MOD_ROLE)]), "ready"),
        (of_rule("exempt_roles", [], ["999"]), "gone"),
        (of_rule("mention_limit", 1, 2), "gone"),  # not in a rule of words
        (onboard("channels", [], [str(CHAT)]), "ready"),
        (onboard("questions", [], [question(HELPER_ROLE)]), "ready"),
        (onboard("questions", [], [question(999)]), "gone"),
    ],
)
def test_conflicts_of_the_settings(operation: SetOperation, expected: str) -> None:
    checks = planner.check(community(), [operation])
    assert checks["op1"].outcome == expected
    assert parse(json.loads(json.dumps(dump([operation])))) == [operation]


@pytest.mark.parametrize(
    "operation",
    [
        setting("name", "a", "b"),  # too short
        setting("verification", 0, 5),
        setting("afk_timeout", 300, 301),
        setting("afk_channel", None, "x"),
        setting("features", [], ["COMMUNITY"]),
        of_rule("words", [], ["a", "a"]),
        of_rule("words", [], ["a" * 61]),
        of_rule("patterns", [], ["a"] * 11),
        of_rule("timeout", 0, 2419201),
        of_rule("trigger", 1, 2),
        onboard("questions", [], [{"title": "x"}]),
        onboard("questions", [], [{**question(1), "answers": []}]),
        MoveOperation("op1", "server", GUILD, Place(None, None), Place(None, 1)),
        DeleteOperation("op1", "onboarding", GUILD, "0" * 32),
        CreateOperation("op1", "rule", -1, "Links", 2),
    ],
)
def test_invalid_settings(operation: Operation) -> None:
    with pytest.raises(PikitError):
        parse(dump([operation]))


def test_who_can_change_the_settings() -> None:
    base = community()
    helper = state.Who(HELPER, frozenset({HELPER_ROLE}))
    for operation, expected in (
        (setting("name", "Server", "Club"), True),
        (of_rule("block", True, False), True),
        (of_rule("timeout", 0, 60), True),
        (onboard("questions", [], [question(HELPER_ROLE)]), True),
        # Whoever answers would get a role over the one of whoever changes it.
        (onboard("questions", [], [question(BOT_ROLE)]), False),
        (onboard("questions", [], [question(GUILD)]), False),
    ):
        assert planner.allowed(base, MODERATOR, [operation]) is expected, operation
        assert not planner.allowed(base, helper, [operation])
    # Without Manage Server, the bot cannot even see the rules.
    weak = community(rules=None, me=helper)
    checks = planner.check(weak, [of_rule("block", True, False)])
    assert planner.problem(checks) == "locked"
    no_timeouts = base.with_role(
        replace(base.roles[MOD_ROLE], permissions=MANAGE_GUILD)
    )
    assert not planner.allowed(no_timeouts, MODERATOR, [of_rule("timeout", 0, 60)])


def test_what_discord_would_not_accept() -> None:
    base = community()
    many = {id: state.Channel(id, "c", 0) for id in range(500, 510)}
    big = replace(base, channels={**base.channels, **many})
    ids = [str(id) for id in many]
    writes = big.with_role(replace(big.roles[GUILD], permissions=VIEW | SEND))
    on = onboard("enabled", False, True, "op2")
    new = CreateOperation("op1", "rule", -1, "New", 4)
    for server, operations, expected in (
        (base, [setting("verification", 1, 0)], "community"),
        (base, [setting("rules_channel", str(RULES), None)], "community"),
        (replace(base, features=frozenset()), [setting("verification", 1, 0)], None),
        (
            replace(base, features=frozenset()),
            [setting("rules_channel", str(RULES), str(CHAT))],
            "unavailable",
        ),
        (base, [of_rule("words", ["bad"], [])], "rule"),
        (base, [of_rule("block", True, False)], "rule"),
        (base, [of_rule("allowed", [], [f"w{i}" for i in range(101)])], "rule"),
        (
            base,
            [
                of_rule("block", True, False),
                of_rule("alert", None, str(CHAT), "op2"),
            ],
            None,
        ),
        (base, [new], None),
        (
            base,
            [new, CreateOperation("op2", "rule", -2, "Other", 4)],
            "limit",
        ),
        (writes, [onboard("channels", [], ids[:6]), on], "onboarding"),
        (writes, [onboard("channels", [], ids[:7]), on], None),
        (
            writes.with_role(replace(big.roles[GUILD], permissions=VIEW)),
            [onboard("channels", [], ids[:7]), on],
            "onboarding",
        ),
        (base, [onboard("questions", [], [question()])], "answers"),
    ):
        assert planner.review(server, operations)[1] == expected, operations


def test_risk_of_the_settings() -> None:
    base = community()
    for operation, expected in (
        (setting("verification", 3, 1), "safety"),
        (setting("verification", 1, 3), None),
        (setting("name", "Server", "Club"), None),
        (of_rule("enabled", True, False), "safety"),
        (of_rule("words", [], ["x"]), None),
        (onboard("questions", [], [question(MOD_ROLE)]), "sensitive"),
        (onboard("questions", [], [question(HELPER_ROLE)]), None),
        (DeleteOperation("op1", "rule", RULE, "0" * 32), "deletes"),
    ):
        assert planner.risk(base, operation) == expected, operation


def test_differences_of_the_settings() -> None:
    base = community(settings={**community().settings, "system_channel": str(CHAT)})
    after = replace(
        base,
        name="Club",
        rules={RULE: rule(words=["bad", "x"]), 401: rule(3, 401)},
        onboarding={**(base.onboarding or {}), "enabled": True},
    )
    found = {(d.type, d.path) for d in planner.differences(base, after)}
    assert found == {
        ("server", "name"),
        ("rule", "words"),
        ("rule", "create"),
        ("onboarding", "enabled"),
    }
    # Nobody changed the setting: it stopped using what was deleted.
    [gone] = planner.differences(base, base.without_channel(CHAT))
    assert (gone.type, gone.path) == ("channel", "delete")
    # What could not be read has not been deleted.
    assert planner.differences(base, replace(base, rules=None, onboarding=None)) == []
    data = json.loads(json.dumps(state.dump_server(base)))
    assert state.load_server(data, base) == base
    old = {key: data[key] for key in ("roles", "channels")}
    assert state.load_server(old, base) == base


def test_undoing_a_deleted_rule() -> None:
    base = community()
    saved = planner.read(base, DeleteOperation("op1", "rule", RULE, ""))
    # What it mentioned was deleted together with it, and is created again.
    saved["settings"]["alert"] = str(CHAT)
    chat = planner.read(base, DeleteOperation("op1", "channel", CHAT, ""))
    found = opposite(
        [
            ("rule", RULE, "delete", saved, None),
            ("channel", CHAT, "delete", chat, None),
        ]
    )
    assert parse(dump(found)) == found
    [made] = [i for i in found if isinstance(i, CreateOperation) and i.type == "rule"]
    values = {i.path: i.after for i in found if i.target == made.target}
    [channel] = [
        i for i in found if isinstance(i, CreateOperation) and i.type == "channel"
    ]
    assert values["words"] == ["bad"]
    assert values["alert"] == state.to_key(channel.target)


def manage(world: World) -> None:
    """Let the bot and a moderator do everything that these tests need."""
    for id in (BOT_ROLE, MOD_ROLE):
        world.discord.role(id).permissions |= MANAGE_GUILD | ROLES | 1 << 40


def test_apply_and_undo_settings(play: Any) -> None:
    async def scenario(world: World) -> None:
        discord = world.discord
        manage(world)
        discord.features = ["COMMUNITY"]
        discord.verification_level, discord.explicit_content_filter = 1, 2
        discord.system_channel_flags = 0b10010
        discord.onboarding = {
            "guild_id": str(GUILD),
            "prompts": [],
            "default_channel_ids": [],
            "enabled": False,
            "mode": 0,
        }
        proposal = await propose(
            setting("name", "Server", "Club"),
            setting("welcome", True, False, "op2"),
            setting("system_channel", None, "new:1", "op3"),
            CreateOperation("op4", "channel", -1, "log", 0),
            CreateOperation("op5", "rule", -2, "Words", 1),
            change(-2, "words", [], ["b", "a"], "op6", "rule"),
            change(-2, "alert", None, "new:1", "op7", "rule"),
            onboard("questions", [], [question(HELPER_ROLE)], "op8"),
        )
        assert await world.ask("apply", proposal) is None
        assert await world.status(proposal) == "applied"
        made = discord.last_id
        [found] = discord.rules
        assert found.trigger_metadata.keyword_filter == ["b", "a"]
        kinds = [int(action.kind) for action in found.actions]
        assert (found.name, kinds) == ("Words", [1, 2])
        [log] = [c for c in discord.channels.values() if c.name == "log"]
        assert (discord.name, discord.system_channel_id) == ("Club", log.id)
        # The flags of the rest of the messages are the ones that there were.
        assert discord.system_channel_flags == 0b10011
        assert discord.onboarding["prompts"][0]["title"] == "Do you play?"
        assert made > 5000
        assert {error for _, error in await world.steps()} == {None}
        # All the changes of the server are a single request.
        assert (
            sum(isinstance(e[1], dict) and "name" in e[1] for e in discord.edits) == 1
        )

        assert await world.ask("undo", proposal) is None
        [(undo,)] = await sql("SELECT id FROM pikit_proposal WHERE number = 2")
        assert await world.ask("apply", undo, confirmed=True) is None
        assert await world.status(undo) == "applied"
        assert (discord.name, discord.rules) == ("Server", [])
        assert discord.system_channel_flags == 0b10010
        assert discord.onboarding["prompts"] == []
        assert log.id not in discord.channels

    play(scenario)


def test_a_rule_changed_meanwhile(play: Any) -> None:
    async def scenario(world: World) -> None:
        discord = world.discord
        manage(world)
        sent = guild_settings.rule_creation(rule(words=["bad"]), [])
        discord.rules = [Automod(discord, RULE, sent)]
        server = await world.pikit.read(GUILD)
        proposal = await propose(remove_rule(server))
        discord.rules[0].enabled = False
        assert await world.ask("apply", proposal, confirmed=True) == "conflict"

        proposal = await propose(remove_rule(await world.pikit.read(GUILD)))
        assert await world.ask("apply", proposal, confirmed=True) is None
        assert discord.rules == []
        # It is created again like it was, even if it was off.
        await world.ask("undo", proposal)
        [(undo,)] = await sql("SELECT id FROM pikit_proposal WHERE number = 3")
        assert await world.ask("apply", undo) is None
        [found] = discord.rules
        assert (found.enabled, found.trigger_metadata.keyword_filter) == (
            False,
            ["bad"],
        )

    play(scenario)


def remove_rule(server: state.Server) -> DeleteOperation:
    return DeleteOperation(
        "op1", "rule", RULE, state.digest((server.rules or {})[RULE])
    )


def test_the_lost_answer_of_a_rule(play: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(runtime, "_LOOK_GAP", 0)

    async def scenario(world: World) -> None:
        manage(world)
        world.discord.plans["after_create"] = [error(500)]
        proposal = await propose(
            CreateOperation("op1", "rule", -1, "Words", 1),
            change(-1, "words", [], ["x"], "op2", "rule"),
        )
        await world.ask("apply", proposal)
        await world.settle(wait=True)
        assert await world.status(proposal) == "applied"
        assert len(world.discord.rules) == 1

    play(scenario)


def test_settings_changed_in_discord(
    play: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(outside, "_QUIET", 0)
    Action = rcrd.AuditLogAction

    async def scenario(world: World) -> None:
        discord = world.discord
        manage(world)
        look = world.pikit.outside
        discord.rules = [
            Automod(
                discord, RULE, guild_settings.rule_creation(rule(words=["bad"]), [])
            )
        ]
        look.touched(GUILD)
        await world.settle()
        discord.name = "Club"
        discord.rules[0].enabled = False
        look.entry(entry(MOD, Action.GUILD_UPDATE, 0, "name"))
        look.entry(entry(HELPER, Action.AUTO_MODERATION_RULE_UPDATE, RULE, "enabled"))
        await world.settle()
        rows = await sql(
            "SELECT type, path, actor_id, before, after, names FROM pikit_history ORDER BY type"
        )
        assert [tuple(row)[:5] for row in rows] == [
            ("rule", "enabled", HELPER, True, False),
            ("server", "name", MOD, "Server", "Club"),
        ]
        assert rows[0].names == {str(RULE): ["Words", "rule"]}
        shown = "".join(
            str(part.to_dict())
            for part in views.history(await store.history(GUILD, 5), None)
        )
        assert "The server" in shown and "**Words**: being on" in shown

        # The cache does not have the rules, so they are only read if an event is about them.
        discord.is_cached = True
        reads = []
        read = world.pikit.read

        async def count(guild_id: int) -> state.Server:
            reads.append(guild_id)
            return await read(guild_id)

        monkeypatch.setattr(world.pikit, "read", count)
        look.touched(GUILD)
        await world.settle()
        assert reads == []
        look.touched(GUILD, deep=True)
        await world.settle()
        assert reads == [GUILD]

    play(scenario)


def test_settings_with_the_real_client(play: Any) -> None:
    async def scenario(world: World) -> None:
        api = Server()
        api.guild = {"features": ["COMMUNITY"], "explicit_content_filter": 2}
        granted = MANAGE | MANAGE_GUILD | ROLES | 1 << 40
        api.role(str(MOD_ROLE))["permissions"] = str(granted)
        async with connected(api) as (bot, _):
            wrapped: Any = SimpleNamespace(
                http=bot.http, user=SimpleNamespace(id=ME), switches=world.discord
            )
            world.pikit = Pikit(wrapped)
            proposal = await propose(
                setting("description", "", "Hello"),
                setting("verification", 0, 2, "op2"),
                setting("system_channel", None, str(CHAT), "op3"),
                setting("tips", True, False, "op4"),
                CreateOperation("op5", "rule", -1, "Mentions", 5),
                change(-1, "mention_limit", 20, 5, "op6", "rule"),
                change(-1, "timeout", 0, 60, "op7", "rule"),
                onboard("questions", [], [question(channels=[CHAT])], "op8"),
            )
            assert await world.ask("apply", proposal) is None
            assert await world.steps() == [("done", None)] * 8
            sent = {(m, p): b for m, p, b in api.asked if m != "get" and b}
            assert sent["patch", f"/guilds/{GUILD}"] == {
                "description": "Hello",
                "verification_level": 2,
                "system_channel_id": str(CHAT),
                "system_channel_flags": 4,
            }
            made = sent["post", f"/guilds/{GUILD}/auto-moderation/rules"]
            assert made["trigger_metadata"]["mention_total_limit"] == 5
            assert [action["type"] for action in made["actions"]] == [1, 3]
            [prompt] = sent["put", f"/guilds/{GUILD}/onboarding"]["prompts"]
            assert prompt["options"][0]["channel_ids"] == [str(CHAT)]

            proposal = await propose(change(950, "raids", False, True, type="rule"))
            assert await world.ask("apply", proposal) is None
            server = await world.pikit.read(GUILD)
            now = state.digest((server.rules or {})[950])
            proposal = await propose(DeleteOperation("op1", "rule", 950, now))
            assert await world.ask("apply", proposal, confirmed=True) is None
            assert api.rules == []

    play(scenario)


# -- applying it later


def later(**time: float) -> dict[str, Any]:
    return {"at": (datetime.now(UTC) + timedelta(**time)).isoformat()}


async def arrive(minutes: float = 0) -> None:
    """The time of everything that is scheduled was some minutes ago."""
    await sql(
        "UPDATE pikit_proposal SET scheduled_at = now() - make_interval(secs => :s) "
        "WHERE status = 'scheduled'",
        s=minutes * 60 + 1,
    )


def test_scheduling(play: Any) -> None:
    async def scenario(world: World) -> None:
        discord = world.discord
        proposal = await propose(rename(CHAT, "chat", "talk"))
        for data in (
            None,
            {"at": "tomorrow"},
            {"at": "2030-01-01T00:00:00"},
            later(hours=-1),
            later(days=91),
        ):
            assert await world.ask("schedule", proposal, data=data) == "time"
        # Everything is checked before too, to not find it out at that moment.
        when = later(hours=2)
        assert (
            await world.ask("schedule", proposal, HELPER, data=when) == "no_permission"
        )
        assert await world.ask("schedule", proposal, edit=2, data=when) == "edited"
        assert await world.ask("schedule", proposal, data=when) is None
        assert await world.status(proposal) == "scheduled"
        assert discord.edits == [] and discord.channels[CHAT].name == "chat"
        text = str(
            [
                p.to_dict()
                for p in views.proposal(await store.proposal(GUILD, proposal), None)
            ]
        )
        assert "Scheduled" in text and f"user{MOD}" in text

        # It is one more of the open ones, and can only be scheduled once.
        assert await world.ask("schedule", proposal, data=when) == "status"
        assert await world.ask("unschedule", proposal) is None
        assert await world.status(proposal) == "draft"
        assert await world.ask("unschedule", proposal) == "status"
        rows = await sql("SELECT scheduled_at, schedule FROM pikit_proposal")
        assert rows == [(None, None)]

        await world.ask("schedule", proposal, data=when)
        await arrive()
        await world.settle()
        assert await world.status(proposal) == "applied"
        assert discord.channels[CHAT].name == "talk"
        [run] = await sql("SELECT actor_id, status FROM pikit_run")
        assert run == (MOD, "applied")

    play(scenario)


def test_everything_is_checked_again_at_that_time(play: Any) -> None:
    async def scenario(world: World) -> None:
        discord = world.discord

        async def fail(change: Callable[[], Any], code: str) -> None:
            proposal = await propose(rename(CHAT, "chat", "talk"))
            assert await world.ask("schedule", proposal, data=later(hours=1)) is None
            change()
            await arrive()
            await world.settle()
            assert await world.status(proposal) == "failed", code
            [(found, steps)] = await sql(
                "SELECT error, (SELECT count(*) FROM pikit_step WHERE run_id = r.id) "
                "FROM pikit_run r WHERE proposal_id = :p",
                p=proposal,
            )
            assert (found, steps) == (code, 0)
            assert discord.edits == []
            await world.ask("cancel", proposal)

        chat = discord.channels[CHAT]
        await fail(lambda: setattr(chat, "name", "lobby"), "conflict")
        chat.name = "chat"
        # Whoever scheduled it is not a moderator anymore, or left.
        await fail(lambda: discord.members.update({MOD: []}), "no_permission")
        discord.members[MOD] = [MOD_ROLE]
        await fail(lambda: discord.members.pop(MOD), "not_member")
        discord.members[MOD] = [MOD_ROLE]
        await fail(lambda: discord.off.add(GUILD), "module_off")
        discord.off.clear()

        # The bot was not there for a long time, so nobody expects it anymore.
        proposal = await propose(rename(CHAT, "chat", "talk"))
        await world.ask("schedule", proposal, data=later(hours=1))
        await arrive(minutes=61)
        await world.settle()
        assert await sql("SELECT error FROM pikit_run ORDER BY id DESC LIMIT 1") == [
            ("late",)
        ]
        # But a restart of some minutes does not matter.
        await world.ask("schedule", proposal, data=later(hours=1))
        await arrive(minutes=20)
        await world.crash()
        await sql("UPDATE pikit_guild SET lock_token = NULL, lock_until = NULL")
        await world.settle()
        assert await world.status(proposal) == "applied"

    play(scenario)


def test_scheduling_with_approvals(play: Any) -> None:
    async def scenario(world: World) -> None:
        await configure(approvals=1)
        proposal = await propose(rename(CHAT, "chat", "talk"))
        assert await world.ask("review", proposal) is None
        when = later(hours=1)
        assert await world.ask("schedule", proposal, data=when) == "needs_approval"
        assert await world.ask("approve", proposal, HELPER) is None
        assert await world.ask("schedule", proposal, data=when) is None
        # An approval that does not count anymore at that time.
        world.discord.members.pop(HELPER)
        await arrive()
        await world.settle()
        assert await world.status(proposal) == "failed"
        assert await sql("SELECT error FROM pikit_run") == [("needs_approval",)]
        # The owner scheduled it without them.
        assert await world.ask("schedule", proposal, OWNER, data={**when}) is not None
        bypass = {**when, "bypass": True}
        assert await world.ask("schedule", proposal, OWNER, data=bypass) is None
        await arrive()
        await world.settle()
        assert await world.status(proposal) == "applied"
        rows = await sql("SELECT bypassed FROM pikit_run ORDER BY id DESC LIMIT 1")
        assert rows == [(True,)]

    play(scenario)


def test_waiting_for_another_one(play: Any) -> None:
    async def scenario(world: World) -> None:
        proposal = await propose(rename(CHAT, "chat", "talk"))
        await world.ask("schedule", proposal, data=later(hours=1))
        await arrive()
        [item] = await store.scheduled(60)
        assert await store.lock(GUILD, "other", 60)
        with pytest.raises(runtime._Busy):
            await world.pikit._start_scheduled(item)
        assert await world.status(proposal) == "scheduled"
        await store.unlock(GUILD, "other")
        # Applying it before its time is also possible.
        assert await world.ask("apply", proposal) is None
        assert await world.status(proposal) == "applied"
        await store.fail_scheduled(item, "late")  # it does nothing now
        assert await world.status(proposal) == "applied"

    play(scenario)


# -- using the changes again


async def save_template(operations: list[Operation], names: dict[str, Any]) -> int:
    [(id,)] = await sql(
        "INSERT INTO pikit_template (guild_id, name, author_id, author_name, operations, names) "
        "VALUES (100, 'Mine', 10, 'mod', CAST(:o AS jsonb), CAST(:n AS jsonb)) RETURNING id",
        o=json.dumps(dump(operations)),
        n=json.dumps(names),
    )
    return id


def test_duplicating(play: Any) -> None:
    async def scenario(world: World) -> None:
        proposal = await propose(
            rename(CHAT, "chat", "talk"),
            CreateOperation("op2", "channel", -1, "plans", 0),
            change(-1, "topic", "", "Hi", "op3"),
            change(CHAT, "nsfw", False, False, "op4"),
            title="Names",
        )
        assert await world.ask("apply", proposal) is None
        world.discord.channels[CHAT].name = "lobby"
        assert await world.ask("duplicate", proposal, HELPER) is None
        [(copy, title, status, author)] = await sql(
            "SELECT id, title, status, author_id FROM pikit_proposal WHERE number = 2"
        )
        assert (title, status, author) == ("Names", "draft", HELPER)
        found = (await store.proposal(GUILD, copy)).read()
        # It starts from how the server is now, and creates its own things.
        assert found[0] == rename(CHAT, "lobby", "talk")
        assert found[1:] == [
            CreateOperation("op2", "channel", -1, "plans", 0),
            change(-1, "topic", "", "Hi", "op3"),
            change(CHAT, "nsfw", False, False, "op4"),
        ]
        assert await world.ask("apply", copy) is None
        assert await world.ask("duplicate", proposal, 999) == "not_member"

    play(scenario)


def test_templates(play: Any) -> None:
    async def scenario(world: World) -> None:
        # It was written in another server, where the same things have other IDs.
        names = {
            "9001": ["Chat", 0],
            "9002": ["role302", "role"],
            "9003": ["nothing", 0],
            "9000": ["@everyone", "role"],
        }
        world.discord.role(GUILD).name = "@everyone"
        template = await save_template(
            [
                rename(9001, "old", "talk"),
                change(9001, "overwrites.9002.send_messages", "deny", "allow", "op2"),
                change(9001, "overwrites.9000.send_messages", "inherit", "deny", "op3"),
                rename(9003, "nothing", "x", "op4"),
                change(9000, "name", "Old", "Club", "op5", "server"),
            ],
            names,
        )
        assert await world.ask("template", None, data={"template": template}) is None
        [(id, title)] = await sql("SELECT id, title FROM pikit_proposal")
        assert title == "Mine"
        proposal = await store.proposal(GUILD, id)
        assert proposal.read() == [
            rename(CHAT, "chat", "talk"),
            change(
                CHAT,
                f"overwrites.{HELPER_ROLE}.send_messages",
                "inherit",
                "allow",
                "op2",
            ),
            change(CHAT, f"overwrites.{GUILD}.send_messages", "inherit", "deny", "op3"),
            # What is not here stays, for whoever is editing to decide.
            rename(9003, "nothing", "x", "op4"),
            change(GUILD, "name", "Server", "Club", "op5", "server"),
        ]
        assert proposal.names["9003"] == ["nothing", 0]

        only = await save_template([rename(9003, "nothing", "x")], names)
        for data, code in (
            ({"template": only}, "nothing_here"),
            ({"template": 10**9}, "no_template"),
            ({"template": "1"}, "invalid"),
            (None, "invalid"),
        ):
            assert await world.ask("template", None, data=data) == code
        await sql("UPDATE pikit_template SET guild_id = 101")
        data = {"template": template}
        assert await world.ask("template", None, data=data) == "no_template"
        with pytest.raises(IntegrityError):
            for _ in range(26):
                await save_template([], {})

    play(scenario)


def test_two_things_with_the_same_name() -> None:
    base = full()
    names = {"9001": ["chat", 0], "9002": ["CHAT", 0], "9003": ["news", 0]}
    operations: list[Operation] = [
        rename(9001, "chat", "a"),
        rename(9002, "chat", "b", "op2"),
        rename(9003, "news", "c", "op3"),  # here it is of another type
    ]
    found = planner.adapt(base, operations, names)
    assert [item.target for item in found] == [CHAT, 9002, 9003]
    assert parse(dump(found)) == found


# -- languages


def _shown(data: Any) -> list[str]:
    """Every text that people see, also the ones of the buttons."""
    if isinstance(data, list):
        return [found for item in data for found in _shown(item)]
    if not isinstance(data, dict):
        return []
    found = [
        data[key]
        for key in ("content", "label", "placeholder", "description")
        if isinstance(data.get(key), str)
    ]
    assert len(data.get("label") or "") <= 80
    return found + [item for value in data.values() for item in _shown(value)]


class Person:
    """Someone who uses the commands and the buttons. Keeps everything that is answered."""

    def __init__(self, world: World, user_id: int = MOD) -> None:
        self.world, self.seen = world, []
        self.bundle = ProposalBundle(world.discord, world.pikit)  # ty: ignore[invalid-argument-type]
        self.guild_id = GUILD
        self.member = SimpleNamespace(
            id=user_id, permissions=rcrd.Permissions.MANAGE_GUILD
        )
        self.modal_values: dict[str, Any] = {}

    async def defer(self, **_: Any) -> None: ...

    async def respond(self, *, components: Any, **_: Any) -> None:
        self.seen += _shown([part.to_dict() for part in components])

    async def send_modal(self, _: str, title: str, fields: Any) -> None:
        data = [field.to_dict() for field in fields]
        assert len(title) <= 45 and all(len(item["label"]) <= 45 for item in data)
        self.seen += [title, *_shown(data)]

    async def use(self, listener: Any, *args: Any) -> None:
        """Like the bot does, which sets the language and explains the errors."""
        handler: Any = ProposalBundle.on_command_error
        with self.world.discord.use_locale(self.world.discord.locale):
            try:
                await listener.callback(self.bundle, self, *args)
            except PikitError as problem:
                await handler.callback(self.bundle, self, problem)


def _translator(locale: str | None) -> Any:
    """Without a language, every translation is marked, to find the texts that do not have one."""
    if locale is not None:
        return Translator(path=LOCALES, default_locale="en")
    return SimpleNamespace(translate_sync=lambda text, *_, **__: f"«{text}»")


def _unmarked(text: str) -> str:
    """What is left without the translations, the mentions and the names."""
    while (inner := re.sub(r"«[^«»]*»", "", text)) != text:
        text = inner
    return re.sub(r"<[^>]*>|[#🔊]\w+|\*\*[^*]*\*\*|ID \d+|kbps|720p", "", text)


_LOCALE_NAMES = [None, *sorted(path.name for path in LOCALES.iterdir())]


@pytest.mark.parametrize("locale", _LOCALE_NAMES)
def test_every_change_is_translated(locale: str | None) -> None:
    """Every setting with every value that has a name, and every way of moving something."""
    discord = Discord()
    discord.translator = _translator(locale)
    names = {"1": ["ñ1", 0], "2": ["ñ2", 4], "3": ["ñ3", "role"]}
    nowhere, first = {"parent": None, "after": None}, {"parent": "2", "after": None}
    changes: list[tuple[str, str, Any, Any]] = [
        ("channel", "create", None, {"parent": None}),
        ("channel", "create", None, {"parent": "2"}),
        ("channel", "delete", {}, None),
        ("server", "raids", False, True),
        ("onboarding", "enabled", True, False),
        ("channel", "slowmode", 0, 5),
        ("channel", "topic", "", "1"),
        ("channel", "reaction", "", "123"),
        ("rule", "words", [], ["a"]),
        ("rule", "presets", [1, 2, 3], []),
        ("rule", "exempt_roles", [], ["3"] * 7),
        ("server", "rules_channel", None, "1"),
        ("channel", PLACE, nowhere, {"parent": None, "after": "3"}),
        ("channel", PLACE, nowhere, nowhere),
        ("channel", PLACE, first, nowhere),
        ("channel", PLACE, first, {"parent": None, "after": "3"}),
        ("channel", PLACE, nowhere, first),
        ("channel", PLACE, nowhere, {"parent": "2", "after": "3"}),
    ]
    for path, values in views._VALUES.items():
        changes += [("channel", path, value, value) for value in values]
    for path in views._SETTINGS:
        if (
            path not in views._VALUES
            and path not in ("words", "patterns", "allowed", "presets", "questions")
            and path not in ("slowmode", "archive_after", "bitrate", "tags", "reaction")
            and not any(path == other for _, other in state.REFERENCES)
        ):
            changes.append(("x", path, False, True))
    for name in permissions.PERMISSIONS:
        changes.append(("role", f"permissions.{name}", False, True))
        for found in ("allow", "deny", "inherit"):
            changes.append(("channel", f"overwrites.3.{name}", "allow", found))
    with discord.use_locale(locale or "marked"):
        for kind, path, before, after in changes:
            shown = views._sentence(kind, 1, path, before, after, names)
            assert "{" not in shown
            if locale is None:
                # The ones with names inside are in bold, so look at them before.
                plain = _unmarked(shown.replace("**", ""))
                assert not re.search(r"[A-Za-z]{2}", plain), shown
        for code in ERRORS:
            [text] = _shown([part.to_dict() for part in views.error(code)])
            assert locale is not None or "«" in text
    # What is written has to have a name.
    assert views.PERMISSIONS.keys() == permissions.PERMISSIONS.keys()


@pytest.mark.parametrize("locale", _LOCALE_NAMES)
def test_every_message_is_translated(play: Any, locale: str | None) -> None:
    async def scenario(world: World) -> None:
        discord, bundle = world.discord, ProposalBundle
        discord.locale = locale or "marked"
        discord.translator = _translator(locale)
        sent: list[str] = []

        async def send(bot: Any, notice: Any, parts: Any) -> int | None:
            sent.extend(_shown([part.to_dict() for part in parts]))
            return 777

        async def settled() -> None:
            await sql("UPDATE pikit_proposal SET updated_at = now() - interval '6 s'")
            await world.settle()

        runtime_send, runtime.send = runtime.send, send
        try:
            mod, helper = Person(world), Person(world, HELPER)
            await mod.use(bundle.list_proposals)
            await mod.use(bundle.history)
            await configure(channel_id=CHAT, approvals=1)
            await sql("UPDATE pikit_settings SET updated_at = now() - interval '1 day'")
            number = await propose(
                rename(CHAT, "chat", "ñ1"), rename(RULES, "rules", "ñ2", "op2")
            )
            await mod.use(bundle.show, 1)
            await mod.use(bundle.show, 99)
            await world.ask("review", number)
            await settled()
            assert sent
            await mod.use(bundle.approve, number, 1)
            await helper.use(bundle.changes, number, 1)
            helper.modal_values = {"text": "1"}
            await helper.use(bundle.on_changes, number, 1)
            await settled()
            await helper.use(bundle.approve, number, 1)
            await settled()
            await mod.use(bundle.list_proposals)
            await mod.use(bundle.apply, number, 1)
            await settled()
            assert await world.status(number) == "applied"
            await mod.use(bundle.history)
            await mod.use(bundle.show, 1)
            found = await store.by_number(GUILD, 1)
            [change, *_] = await store.history(GUILD, 5)
            operations = [rename(CHAT, "chat", "ñ", f"op{n}") for n in range(20)]
            with discord.use_locale(discord.locale):
                for parts in (
                    views.history(
                        [replace(change, is_ours=False, actor_name="")], None
                    ),
                    views.proposals([replace(found, title="")] * 20, None),
                    views.proposal(
                        replace(
                            found,
                            operations=dump(operations),
                            scheduled_at=datetime.now(UTC),
                            scheduled_by="1",
                        ),
                        None,
                    ),
                    views.proposal(replace(found, title="", undoes_id=1), None),
                    views.proposal(replace(found, operations=[]), None),
                ):
                    mod.seen += _shown([part.to_dict() for part in parts])
        finally:
            runtime.send = runtime_send
        everything = [*sent, *mod.seen, *helper.seen]
        for shown in everything:
            assert "{" not in shown
            if locale is None:
                plain = re.sub(r"\bchat\b|\brules\b|user\d*|[Mm]od\b|#\w+", "", shown)
                assert not re.search(r"[A-Za-z]{2}", _unmarked(plain)), shown
            else:
                assert not re.search(
                    r"Applied|Approve\b|proposal|Rename|Open |approvals|changes", shown
                ), shown

    play(scenario)

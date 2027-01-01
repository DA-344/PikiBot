"""
PikiBot Noncommercial License 1.1.0

(c) Copyright 2026-present, DA-344
"""

from __future__ import annotations

import asyncio
import re
from collections.abc import Awaitable, Callable
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
import sqlalchemy
from babel.messages.pofile import read_po
from fake_discord import ADMIN, CHANNEL, GUILD, USER, Discord, Switches
from sqlalchemy.ext.asyncio import create_async_engine

from PikiBot.API import (
    AutomationEvent,
    AutomationMember,
    AutomationSignal,
    Database,
    EventVariable,
    SystemAutomations,
)
from PikiBot.Core.i18n import Translator
from PikiBot.Modules.Automations.bundles.management import AutomationBundle
from PikiBot.Modules.Automations.core import runtime, store
from PikiBot.Modules.Automations.core.runtime import Automations
from PikiBot.Modules.Automations.skrix.runtime import (
    Event,
    SkrixError,
    compile_rule,
    run_system_rule,
)
from PikiBot.Modules.Support.core.automations import REQUESTER_LEFT

OTHER_GUILD = GUILD + 1
KEY = "Plugins.Example"
LOCALES = Path(runtime.__file__).parents[1] / "locales"
MEMBER = {"id": USER, "name": "alex", "display_name": "Alex"}


SONG = {
    "song::title": EventVariable("The title", "x"),
    "song::plays": EventVariable("n", 1),
}
ALEX = AutomationMember(**MEMBER)


def add_event(
    registry: SystemAutomations, name: str = "song play", *args: Any, **kwargs: Any
) -> AutomationEvent:
    """Register an event from code that looks like the one of a plugin."""
    values = {"registry": registry, "name": name, "args": args or ("A song", SONG)}
    scope = {"__name__": "PikiBot.Plugins.Example.main", "kwargs": kwargs, **values}
    exec("event = registry.register_event(name, *args, **kwargs)", scope)
    event: Any = scope["event"]
    return event


def code(body: str, *, name: str = "example", event: str = "member leave") -> str:
    lines = "\n".join(f"            {line}" for line in body.splitlines())
    return f"automation {name}:\n    trigger:\n        on {event}:\n{lines}\n"


NOTIFY = code("notify(user: member::id)")


def plugin(name: str = "Example") -> tuple[Any, list[AutomationSignal]]:
    """A callback that looks like the one of a plugin, and what it received."""
    received: list[AutomationSignal] = []

    async def callback(signal: AutomationSignal) -> None:
        received.append(signal)
        if signal.data.get("fail"):
            raise RuntimeError("the plugin is broken")

    callback.__module__ = f"PikiBot.Plugins.{name}.main"
    return callback, received


async def leave(automations: Automations, guild_id: int = GUILD) -> None:
    await automations.dispatch(
        Event.MEMBER_LEAVE, guild_id, {"member": MEMBER, "message": None}
    )


# -- without a database


@pytest.mark.parametrize(
    "body",
    [
        'send "spam" to "123"',
        'message "spam"',
        'if true:\n    for x in [1]:\n        send "spam" to "123"',
        "notify(member::id)",
        "print(x: 1)",
    ],
)
def test_they_cannot_send_messages(body: str) -> None:
    with pytest.raises(SkrixError):
        compile_rule(code(body, event="message create"), system=True)


def test_servers_cannot_notify() -> None:
    with pytest.raises(SkrixError):
        compile_rule(NOTIFY)


def test_notify() -> None:
    values = {"member": MEMBER}
    rule = compile_rule(
        code('if member::name is "alex":\n    notify(user: member::id, n: 1 + 1)'),
        system=True,
    )
    assert run_system_rule(rule, Event.MEMBER_LEAVE, values) == [{"user": USER, "n": 2}]
    assert run_system_rule(rule, Event.MEMBER_JOIN, values) == []
    many = compile_rule(code("for x in [1, 2, 3, 4]:\n    notify(x: x)"), system=True)
    with pytest.raises(SkrixError):
        run_system_rule(many, Event.MEMBER_LEAVE, values)


def test_the_ones_of_the_modules_are_valid() -> None:
    rule = compile_rule(REQUESTER_LEFT, system=True)
    assert rule.name == "requester_left" and rule.description


def test_registering() -> None:
    registry = SystemAutomations()
    callback, _ = plugin()
    with pytest.raises(TypeError):
        registry.register(NOTIFY, lambda signal: None)  # ty: ignore[invalid-argument-type]

    async def outside(signal: AutomationSignal) -> None: ...

    with pytest.raises(ValueError):
        registry.register(NOTIFY, outside)
    assert not registry.loaded
    automation = registry.register(NOTIFY, callback)
    assert automation.extension == KEY
    registry.register(NOTIFY, plugin("ExampleTwo")[0])
    registry.forget(lambda name: f"{name}.".startswith("PikiBot.Plugins.Example."))
    assert [a.extension for a in registry.registered] == ["Plugins.ExampleTwo"]


def test_registering_events() -> None:
    registry = SystemAutomations()
    with pytest.raises(ValueError):  # this is not a plugin
        registry.register_event("song play", "A song")
    for name in ("Song", "song_play", "song  play", "member join", "", "a" * 51):
        with pytest.raises(ValueError):
            add_event(registry, name)
    for path in ("title", "member::age", "Song::title", "a::b::c"):
        with pytest.raises(ValueError):
            add_event(registry, "x", "X", {path: EventVariable("x", 1)})
    event = add_event(registry)
    assert (event.extension, event.member) == (KEY, True)
    with pytest.raises(ValueError):
        add_event(registry)
    registry.forget(lambda name: name == "PikiBot.Plugins.Example")
    assert not registry.events


@pytest.mark.parametrize(
    ("member", "values"),
    [
        (None, {"song::title": "a", "song::plays": 1}),
        (ALEX, {"song::title": "a"}),
        (ALEX, {"song::title": "a", "song::plays": "1"}),
        (ALEX, {"song::title": "a", "song::plays": True}),
        (ALEX, {"song::title": "a", "song::plays": 1, "song::x": 1}),
    ],
)
def test_events_have_what_they_declare(member: Any, values: Any) -> None:
    registry = SystemAutomations()
    with pytest.raises(ValueError):
        registry.dispatch(add_event(registry), GUILD, member=member, values=values)


# -- with a database


@pytest.fixture
def play(
    database_url: str, monkeypatch: pytest.MonkeyPatch
) -> Callable[[Callable[[Discord, Automations], Awaitable[None]]], None]:
    monkeypatch.setattr(runtime, "_PUBLISH_DELAY", 0)

    def run(scenario: Callable[[Discord, Automations], Awaitable[None]]) -> None:
        async def main() -> None:
            await Database.connect(
                create_async_engine(database_url), create_tables=False
            )
            automations = None
            try:
                await sql("DELETE FROM automations_guild_config")
                await sql("DELETE FROM automations_system")
                await sql("DELETE FROM automations_event")
                await sql("DELETE FROM automations_system_disabled")
                discord = Discord()
                automations = Automations(discord)  # ty: ignore[invalid-argument-type]
                await scenario(discord, automations)
            finally:
                if automations is not None:
                    await automations.close()
                await Database.close()

        asyncio.run(main())

    return run


async def sql(query: str, **values: Any) -> list[Any]:
    async with Database.acquire() as session:
        result: Any = await session.execute(sqlalchemy.text(query), values)
        return [tuple(row) for row in result] if result.returns_rows else []


async def saved(automations: Automations) -> list[Any]:
    if automations._publishing is not None:
        await automations._publishing
    return await sql("SELECT extension, name, title, source FROM automations_system")


def test_they_run_until_a_server_disables_them(play: Any) -> None:
    async def scenario(discord: Discord, automations: Automations) -> None:
        callback, received = plugin()
        discord.automations.register(NOTIFY, callback)
        await leave(automations)
        [signal] = received
        assert (signal.event, signal.guild_id) == ("member leave", GUILD)
        assert signal.data == {"user": USER} and signal.values["member"] == MEMBER

        await sql(
            "INSERT INTO automations_system_disabled VALUES (:guild, :key, 'example')",
            guild=GUILD,
            key=KEY,
        )
        automations.invalidate(GUILD)  # what the notification of the database does
        await leave(automations)
        assert len(received) == 1
        await leave(automations, OTHER_GUILD)
        assert len(received) == 2

    play(scenario)


def test_the_database_says_when_one_is_disabled(play: Any, database_url: str) -> None:
    async def scenario(discord: Discord, automations: Automations) -> None:
        callback, received = plugin()
        discord.automations.register(NOTIFY, callback)
        Database.events.start(database_url)
        await leave(automations)
        for _ in range(100):  # until it is listening, as that clears the cache too
            if automations._rules.size == 0:
                break
            await asyncio.sleep(0.05)
        await leave(automations)
        received.clear()
        await sql(
            "INSERT INTO automations_system_disabled VALUES (:guild, :key, 'example')",
            guild=GUILD,
            key=KEY,
        )
        for _ in range(100):
            if automations._rules.size == 0:
                break
            await asyncio.sleep(0.05)
        await leave(automations)
        assert not received

    play(scenario)


def test_a_broken_one_does_not_affect_the_others(play: Any) -> None:
    async def scenario(discord: Discord, automations: Automations) -> None:
        broken, _ = plugin("Broken")
        callback, received = plugin()
        discord.automations.register(code("notify(fail: true)"), broken)
        discord.automations.register(code("notify(x: missing)"), plugin("Bad")[0])
        discord.automations.register(NOTIFY, callback)
        await leave(automations)
        assert len(received) == 1

    play(scenario)


def test_they_are_saved_for_the_dashboard(play: Any) -> None:
    async def scenario(discord: Discord, automations: Automations) -> None:
        discord.extensions = [
            SimpleNamespace(
                contains=lambda name: name == "PikiBot.Plugins.Example",
                info=SimpleNamespace(name="An example"),
            )
        ]
        first = discord.automations.register(NOTIFY, plugin()[0])
        discord.automations.register(NOTIFY, plugin("Other")[0])
        with pytest.raises(ValueError):
            discord.automations.register(NOTIFY, plugin()[0])
        with pytest.raises(ValueError):
            discord.automations.register(code('message "x"', name="b"), plugin()[0])
        assert {*await saved(automations)} == {
            (KEY, "example", "An example", NOTIFY),
            ("Plugins.Other", "example", "Other", NOTIFY),
        }
        discord.automations.unregister(first)
        assert [row[0] for row in await saved(automations)] == ["Plugins.Other"]
        discord.automations.forget(lambda name: True)
        assert await saved(automations) == []

    play(scenario)


def test_the_order_of_the_modules_does_not_matter(play: Any) -> None:
    async def scenario(discord: Discord, automations: Automations) -> None:
        callback, received = plugin()
        discord.automations.register(NOTIFY, callback)
        await automations.close()
        assert not discord.automations.loaded
        discord.automations.register(code('message "x"'), plugin("Bad")[0])
        again = Automations(discord)  # ty: ignore[invalid-argument-type]
        assert discord.automations.loaded and len(again.system) == 1
        await leave(again)
        assert len(received) == 1
        await again.close()

    play(scenario)


def test_old_rules_still_load(play: Any) -> None:
    async def scenario(discord: Discord, automations: Automations) -> None:
        source = code('send "bye" to "200"')
        await store.save_rule(GUILD, "example", source)
        await store.set_enabled(GUILD, "example", True)
        _, rules, disabled = await automations._rules.get(GUILD)
        assert [rule.name for rule in rules] == ["example"] and not disabled

    play(scenario)


async def finish(automations: Automations) -> None:
    while automations._running:
        await asyncio.gather(*automations._running)


def test_events_of_modules(play: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    async def scenario(discord: Discord, automations: Automations) -> None:
        sent: list[Any] = []

        async def deliver(send: Any, guild_id: int, *_: Any) -> None:
            sent.append((guild_id, send.destination(None), send.text))

        monkeypatch.setattr(automations, "_deliver", deliver)
        registry = discord.automations
        source = code(
            'if song::plays > 1:\n    send "{member::display_name}: {song::title}" to "200"',
            event="song play",
        )
        await store.save_rule(GUILD, "example", source)
        await store.set_enabled(GUILD, "example", True)
        _, rules, _ = await automations._rules.get(GUILD)
        assert rules == []  # nobody has that event yet

        event = add_event(registry)
        callback, received = plugin("Other")
        registry.register(code("notify(n: song::plays)", event="song play"), callback)
        for plays in (1, 2):
            values = {"song::title": "Hi", "song::plays": plays}
            registry.dispatch(event, GUILD, member=ALEX, values=values)
            registry.dispatch(event, OTHER_GUILD, member=ALEX, values=values)
            await finish(automations)
        assert sent == [(GUILD, 200, "Alex: Hi")]
        assert sorted(signal.data["n"] for signal in received) == [1, 1, 2, 2]

        registry.unregister_event(event)
        registry.dispatch(event, GUILD, member=ALEX, values=values)
        await finish(automations)
        assert len(sent) == 1 and (await automations._rules.get(GUILD))[1] == []

    play(scenario)


def test_events_are_saved_for_the_dashboard(play: Any) -> None:
    async def scenario(discord: Discord, automations: Automations) -> None:
        event = add_event(discord.automations)
        with pytest.raises(ValueError):
            add_event(discord.automations)
        add_event(discord.automations, "shop close", "The shop closes", member=False)
        await saved(automations)
        query = "SELECT name, title, label, member, variables FROM automations_event ORDER BY name"
        assert await sql(query) == [
            ("shop close", "Example", "The shop closes", False, []),
            (
                "song play",
                "Example",
                "A song",
                True,
                [
                    {"path": "song::title", "label": "The title", "example": "x"},
                    {"path": "song::plays", "label": "n", "example": 1},
                ],
            ),
        ]
        discord.automations.unregister_event(event)
        await saved(automations)
        assert len(await sql(query)) == 1

    play(scenario)


def test_modules_that_are_off(play: Any) -> None:
    async def scenario(discord: Discord, automations: Automations) -> None:
        switches = Switches()
        discord.switches.attach(switches)
        callback, received = plugin()
        discord.automations.register(NOTIFY, callback)
        await store.save_rule(GUILD, "example", code('send "bye" to "200"'))
        await store.set_enabled(GUILD, "example", True)
        sent = []

        async def deliver(send: Any, guild_id: int, *_: Any) -> None:
            sent.append(send.text)

        automations._deliver = deliver
        # The ones of the other modules do not depend on Automations.
        switches.off = {(GUILD, "Modules.Automations")}
        await leave(automations)
        assert (len(sent), len(received)) == (0, 1)

        switches.off = {(GUILD, KEY)}
        discord.switches.attach(switches)  # clears the cache
        await leave(automations)
        await leave(automations, OTHER_GUILD)
        assert (len(sent), [signal.guild_id for signal in received]) == (
            1,
            [GUILD, OTHER_GUILD],
        )
        discord.switches.attach(None)

    play(scenario)


# -- languages


class Admin:
    """Someone who uses the commands. Keeps everything that is answered."""

    def __init__(self, discord: Discord, automations: Automations) -> None:
        self.discord = discord
        self.bundle = AutomationBundle(automations)
        self.guild_id, self.channel_id = GUILD, CHANNEL
        self.member = discord.members[ADMIN]
        self.seen: list[str] = []
        self.files: list[str] = []

    async def defer(self, **_: Any) -> None: ...

    async def respond(self, content: str = "", *, files: Any = (), **_: Any) -> None:
        self.seen.append(content)
        self.files += [file.data.decode() for file in files]

    async def edit_original_response(self, *, content: str, **_: Any) -> None:
        self.seen.append(content)

    async def use(self, command: Any, *args: Any) -> str:
        """Like the bot does, which sets the language and explains the errors."""
        handler: Any = AutomationBundle.handle_automation_error
        with self.discord.use_locale(self.discord.locale):
            try:
                await command.callback(self.bundle, self, *args)
            except Exception as error:
                await handler.callback(self.bundle, self, error)
        return self.seen[-1]


def script(source: str | bytes, size: int = 1) -> Any:
    async def read() -> bytes:
        return source if isinstance(source, bytes) else source.encode()

    return SimpleNamespace(size=size, read=read)


@pytest.mark.parametrize("locale", [None, *sorted(p.name for p in LOCALES.iterdir())])
def test_everything_but_skrix_is_translated(play: Any, locale: str | None) -> None:
    """Without a language, every translation is marked, to find the texts that do not have one."""

    async def scenario(discord: Discord, automations: Automations) -> None:
        discord.locale = locale or "marked"
        marked: Any = SimpleNamespace(translate_sync=lambda text, *_, **__: f"«{text}»")
        discord.translator = (
            Translator(path=LOCALES, default_locale="en") if locale else marked
        )
        callback, _ = plugin()
        discord.automations.register(NOTIFY, callback)
        admin, commands = Admin(discord, automations), AutomationBundle
        hello = code('message "hello"', event="message create", name="hello")

        await admin.use(commands.list_automations)
        await admin.use(commands.install, script(hello))
        await admin.use(commands.install, script(b"\xff"))
        await admin.use(commands.install, script(hello, size=10**9))
        valid = await admin.use(commands.validate, script(hello))
        assert "`message create`" in valid
        events = await admin.use(commands.preview, "hello", "mensaje")
        assert "`message create`, `message update`, `member join`" in events
        await admin.use(commands.preview, "hello", "member join")
        await admin.use(commands.preview, "hello", "message create")
        [preview] = admin.files
        await admin.use(commands.preview, "x y", "message create")
        await admin.use(commands.enable, "hello", True)
        await admin.use(commands.list_automations)
        await admin.use(commands.enable, "hello", False)
        await admin.use(commands.list_automations)
        for guild_id in (GUILD, OTHER_GUILD):
            channel = SimpleNamespace(id=CHANNEL, guild_id=guild_id)
            await admin.use(commands.ignore, channel, True)
            await admin.use(commands.ignore, channel, False)
        await admin.use(commands.delete, "hello")
        await admin.use(commands.delete, "hello")
        for number in range(store.MAX_RULES + 1):
            last = await admin.use(
                commands.install, script(code("stop trigger", name=f"rule{number}"))
            )
        assert str(store.MAX_RULES) in last
        admin.member = discord.members[USER]
        await admin.use(commands.list_automations)
        admin.member = discord.members[ADMIN]

        for text in [*admin.seen, preview.partition("\n")[0]]:
            if locale is None:
                left = re.sub(r"«[^«»]*»|«[^»]*«[^»]*»[^»]*»", "", text)
                # Names of automations and of extensions.
                left = re.sub(r"`[^`]*`|Example", "", left)
                assert not re.search(r"[A-Za-z]{2}", left), text
            else:
                assert not re.search(r"\b(is now|automations|Saved|the)\b", text), text

        # The errors of Skrix are the ones of a compiler: the same for everybody.
        for broken in ("automation x", code("set x to 1"), code("nothing(1)")):
            with pytest.raises(SkrixError) as caught:
                compile_rule(broken)
            error = str(caught.value)
            assert await admin.use(commands.validate, script(broken)) == error
            assert await admin.use(commands.install, script(broken)) == error
            # One that was saved when it was still valid.
            await sql("DELETE FROM automations_guild_list")
            await store.save_rule(GUILD, "old", broken)
            assert await admin.use(commands.preview, "old", "member join") == error

    play(scenario)


@pytest.mark.parametrize("folder", sorted(LOCALES.iterdir()), ids=lambda p: p.name)
def test_skrix_is_not_in_the_translations(folder: Path) -> None:
    with (folder / "LC_MESSAGES/messages.po").open("rb") as file:
        catalog = read_po(file)
    for message in catalog:
        assert not any("skrix/" in path for path, _ in message.locations)
        for event in Event:
            assert (event in str(message.id)) == (event in str(message.string))
        for word in ("True", "False", "Skrix", "UTF-8"):
            assert (word in str(message.id)) <= (word in str(message.string))

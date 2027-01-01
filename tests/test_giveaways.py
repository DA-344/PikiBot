"""
PikiBot Noncommercial License 1.1.0

(c) Copyright 2026-present, DA-344
"""

from __future__ import annotations

import asyncio
import importlib
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from typing import Any

import pytest
import rcrd
from fake_discord import GUILD, USER
from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine
from test_i18n import make
from test_locales import read

from PikiBot.API import Database, PikiBot

MODULE = PikiBot.DEFAULT_MODULES_PATH / "Giveaways"
LOCALES = ["en", *sorted(path.name for path in (MODULE / "locales").iterdir())]
ROLE, OTHER_ROLE, CHAT, OTHER_CHAT, THREAD = 901, 902, 51, 52, 53
AFK, VOICE, OTHER_VOICE = 60, 61, 62
NOW = datetime(2027, 1, 1, tzinfo=UTC)


def part(name: str) -> Any:
    return importlib.import_module(f"PikiBot.Modules.Giveaways.{name}")


def person(**changes: Any) -> Any:
    values = {"roles": frozenset(), "joined_at": NOW, "boosting": False} | changes
    return part("core.rules").Person(USER, "Ana", **values)


def test_requirements() -> None:
    rules, options = part("core.rules"), part("core.options")

    def enters(found: Any, **who: Any) -> bool:
        return rules.passes(rules.check(found, person(**who), now=NOW))

    def need(**values: Any) -> Any:
        return options.load_options(values)

    role = frozenset({ROLE})
    assert enters(need()) and not enters(need(tag=True))
    assert enters(need(tag=True), tag=True)
    assert enters(need(voice=10), voice=600) and not enters(need(voice=10), voice=599)
    old = NOW - timedelta(days=3)
    assert enters(need(member_days=3), joined_at=old)
    assert not enters(need(member_days=4), joined_at=old)
    assert not enters(need(win_days=4), last_win=old) and enters(need(win_days=4))

    both = {"messages": 5, "required_roles": [ROLE]}
    assert not enters(need(**both), messages=5)
    assert enters(need(**both), messages=5, roles=role)
    either = both | {"match_any": True}
    assert enters(need(**either), messages=5) and enters(need(**either), roles=role)
    assert not enters(need(**either))
    # The limits are never an alternative.
    limits = either | {"win_days": 9, "account_days": 9}
    assert not enters(need(**limits)) and enters(need(**limits), messages=5)
    assert not enters(need(**limits), messages=5, last_win=old)
    blocked = either | {"blocked_roles": [OTHER_ROLE]}
    assert not enters(need(**blocked), messages=5, roles=frozenset({OTHER_ROLE}))
    assert not enters(need(**blocked)) and enters(need(**blocked), messages=5)
    only = need(blocked_roles=[OTHER_ROLE], match_any=True)
    assert enters(only) and not enters(only, roles=frozenset({OTHER_ROLE}))
    skip = need(**blocked, bypass_roles=[3])
    assert enters(skip, roles=frozenset({3, OTHER_ROLE}))
    assert not need(messages=5, match_any=True).any_of


def test_tag() -> None:
    person = part("core.rules").Person

    def wears(guild_id: int, enabled: bool) -> bool:
        worn = SimpleNamespace(identity_guild_id=guild_id, identity_enabled=enabled)
        member: Any = SimpleNamespace(
            id=USER,
            display_name="Ana",
            roles=[],
            joined_at=None,
            premium_since=None,
            user=SimpleNamespace(primary_guild=worn),
        )
        return person.from_member(member, GUILD).tag

    assert [wears(GUILD, True), wears(GUILD, False), wears(1, True)] == [
        True,
        False,
        False,
    ]


def test_durations() -> None:
    parse = part("core.durations").parse_duration
    day = 86_400
    for written, seconds in {
        "2h 30m": 9000,
        "1 day and 2 hours": day + 7200,
        "1 día y 2 horas": day + 7200,
        "3 dies i 2 hores": 3 * day + 7200,
        "2 Tage und 1 Stunde": 2 * day + 3600,
        "1 jour et 30 minutes": day + 1800,
        "2 giorni e 10 minuti": 2 * day + 600,
        "1 mês": 30 * day,
        "2 settimane, 1 ora": 14 * day + 3600,
        "1,5h": 5400,
    }.items():
        assert parse(written) == seconds, written
    for wrong in ("", "soon", "3 potatoes", "5", "5s"):
        with pytest.raises(part("core.errors").GiveawayError):
            parse(wrong)


def test_problems() -> None:
    i18n = part("core.i18n")
    saved = i18n.PROBLEMS["forbidden"].format(channel=5)
    seen = []
    i18n_tr = i18n.tr
    i18n.tr = lambda text, **values: seen.append((text, values)) or text
    try:
        i18n.tr_problem(saved)
        assert i18n.tr_problem("Something <new>") == "Something <new>"
    finally:
        i18n.tr = i18n_tr
    assert seen == [(i18n.PROBLEMS["forbidden"], {"channel": "5"})]


def _cache(states: list[tuple[int, int, bool]]) -> Any:
    """A server with people in its voice channels. 99 is a bot."""
    found = [
        SimpleNamespace(
            user_id=user_id,
            channel_id=channel_id,
            deaf=False,
            self_deaf=deaf,
            member=SimpleNamespace(user=SimpleNamespace(bot=user_id == 99)),
        )
        for user_id, channel_id, deaf in states
    ]
    return SimpleNamespace(
        guild=lambda _: SimpleNamespace(afk_channel_id=AFK, name="Server"),
        channel=lambda id: SimpleNamespace(parent_id=CHAT if id == THREAD else 1),
        member=lambda *_: None,
        voice_states=lambda guild_id: found if guild_id == GUILD else [],
    )


async def _connect(database_url: str) -> None:
    await Database.connect(create_async_engine(database_url), create_tables=False)
    async with Database.acquire() as session:
        await session.execute(text("DELETE FROM giveaways_giveaway"))
        await session.execute(text("DELETE FROM giveaways_guild"))


def test_activity(database_url: str, monkeypatch: pytest.MonkeyPatch) -> None:
    runtime, store, options = (
        part("core.runtime"),
        part("core.store"),
        part("core.options"),
    )
    clock = SimpleNamespace(now=1000.0)
    monkeypatch.setattr(runtime, "monotonic", lambda: clock.now)
    talking = [(10, VOICE, False), (11, VOICE, False), (12, VOICE, True)]
    alone = [(13, OTHER_VOICE, False), (99, OTHER_VOICE, False)]
    away = [(14, AFK, False), (15, AFK, False)]
    cache = _cache(talking + alone + away)

    async def main() -> None:
        await _connect(database_url)
        bot: Any = SimpleNamespace(cache=cache)
        giveaways = runtime.Giveaways(bot)

        async def add(**values: Any) -> int:
            found = await store.create(
                guild_id=GUILD,
                channel_id=CHAT,
                host_id=1,
                prize="Prize",
                duration=60,
                options=options.load_options(values),
            )
            async with Database.acquire() as session:
                query = "UPDATE giveaways_giveaway SET status = 'running' WHERE id = :i"
                await session.execute(text(query), {"i": found})
            return found

        try:
            anywhere = await add(messages=1)
            chosen = await add(messages=1, message_channels=[CHAT], voice=1)
            giveaways._watched = await store.watched()
            for channel in (CHAT, OTHER_CHAT, THREAD):
                giveaways.count_message(GUILD, channel, USER)
                clock.now += 0.5  # too fast, so they are only one
            for channel in (CHAT, OTHER_CHAT, THREAD):
                clock.now += 5
                giveaways.count_message(GUILD, channel, USER)
            giveaways.count_message(GUILD + 1, CHAT, USER)
            people = [10, 11, 12, 13, 14, 15, 99]
            await giveaways.flush()  # the first look
            assert not giveaways._voice_due()
            for _ in range(4):  # the fractions are not lost
                clock.now += 7.75
                await giveaways.flush()
            assert giveaways._voice_due() is False
            clock.now += 30
            assert giveaways._voice_due()
            await giveaways.flush()
            found = await store.history(chosen, GUILD, people)
            assert {user: item.voice for user, item in found.items()} == {
                user: 61 if user in (10, 11) else 0 for user in people
            }
            assert found[USER].messages == 3
            other = (await store.history(anywhere, GUILD, [USER]))[USER]
            assert (other.messages, other.voice, other.last_win) == (4, 0, None)
            # A long pause of the bot is not counted.
            clock.now += 5000
            await giveaways.flush()
            found = await store.history(chosen, GUILD, people)
            assert found[10].voice == 61 + 60
        finally:
            await giveaways.stop()
            await Database.close()

    asyncio.run(main())


def _components(value: Any) -> int:
    """How many there are, as Discord allows 40 in a message."""
    if isinstance(value, dict):
        return int("type" in value and isinstance(value["type"], int)) + sum(
            _components(value[key])
            for key in ("components", "accessory", "component")
            if key in value
        )
    return sum(map(_components, value)) if isinstance(value, list) else 0


class Interaction:
    """A button of a panel that only its user can see."""

    def __init__(self, member: Any, *values: str) -> None:
        self.member, self.values = member, list(values)
        self.guild_id, self.channel_id = GUILD, CHAT
        self.author = SimpleNamespace(id=USER)
        self.message = SimpleNamespace(flags=rcrd.MessageFlags.EPHEMERAL)
        self.shown: list[Any] = []
        self.modal: Any = None
        self.failed = ""

    async def defer(self, **_: Any) -> None: ...

    async def edit_original_response(self, *, components: Any, **_: Any) -> None:
        self.shown = [item.to_dict() for item in components]
        assert _components(self.shown) <= 40

    async def followup(self, *, components: Any, **_: Any) -> None:
        self.failed = str([item.to_dict() for item in components])

    respond = followup

    async def send_modal(self, custom_id: str, title: str, fields: Any) -> None:
        self.modal = custom_id, title, [field.to_dict() for field in fields]
        assert 1 <= len(fields) <= 5 and len(title) <= 45
        for field in self.modal[2]:
            assert len(field["label"]) <= 45, field
            assert len(field.get("description") or "") <= 100, field
            inner = field["component"]
            assert len(inner.get("placeholder") or "") <= 100, field
            for option in inner.get("options") or ():
                assert len(option["label"]) <= 100, option
                assert len(option.get("description") or "") <= 100, option

    def ids(self) -> set[str]:
        found = set()

        def walk(value: Any) -> None:
            if isinstance(value, dict):
                found.add(value.get("custom_id"))
                assert len(value.get("label") or "") <= 80
                assert len(value.get("placeholder") or "") <= 150
                value = list(value.values())
            if isinstance(value, list):
                for item in value:
                    walk(item)

        walk(self.shown)
        return found - {None}


@pytest.mark.parametrize("locale", LOCALES)
def test_builder(
    locale: str, database_url: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Build a giveaway with every requirement, in every language."""
    runtime, store = part("core.runtime"), part("core.store")
    views, forms = part("core.views"), part("bundles.forms")
    panel_type = part("bundles.panel").PanelBundle
    member: Any = SimpleNamespace(
        id=USER, permissions=rcrd.Permissions.ADMINISTRATOR, roles=[]
    )

    def roles(*ids: int) -> Any:
        return [SimpleNamespace(id=i, mention=f"<@&{i}>") for i in ids]

    async def main() -> None:
        await _connect(database_url)
        bot = make(default_locale=locale)
        giveaways = runtime.Giveaways(bot)
        sent: list[Any] = []
        seen: list[Any] = []

        async def send(info: Any, **options: Any) -> Any:
            sent.append([item.to_dict() for item in options["components"]])
            return SimpleNamespace(id=5)

        monkeypatch.setattr(giveaways, "_send", send)
        panel: Any = panel_type(bot, giveaways)

        async def use(name: str, *args: Any, values: tuple = (), **more: Any) -> Any:
            button = Interaction(member, *values)
            await getattr(panel, name)(button, *args, **more)
            seen.extend([button.shown, button.modal, button.failed])
            return button

        try:
            await bot.load_extension(MODULE)  # its translations
            with bot.use_locale(locale):
                hub = await use("hub", 0)
                assert {"gw:new:build", "gw:new:quick"} <= hub.ids()
                for kind in ("build", "quick"):
                    form = (await use("new_form", kind)).modal
                    assert form[0] == f"gw:create:{kind}"
                lasts = form[2][1]["component"]["value"]  # the one in the form is valid
                editor = await use("on_create", "build", "Nitro", lasts, "2", join="2h")
                assert not editor.failed, editor.failed
                [needs] = [i for i in editor.ids() if i.startswith("gw:needs:")]
                info = await store.get(int(needs.split(":")[2]))
                assert info.status == "draft" and info.duration == 86_400
                assert info.options.wait == 22 * 3600
                assert {f"gw:needs:{info.id}", f"gw:launch:{info.id}"} <= editor.ids()
                for section in forms.SECTIONS:
                    await use("edit", info.id, section)

                empty = await use("needs", info.id)
                assert f"gw:need:{info.id}" in empty.ids()
                assert f"gw:match:{info.id}:any" not in empty.ids()
                for name in views.REQUIREMENTS:
                    asked = await use("need", None, info.id, values=(name,))
                    assert (asked.modal is None) == (name in ("boosting", "tag"))
                await use("on_required_roles", info.id, roles(ROLE), "all")
                wrong = await use("on_blocked_roles", info.id, roles(ROLE))
                assert f"<@&{ROLE}>" in wrong.failed
                await use("on_blocked_roles", info.id, roles(OTHER_ROLE))
                await use("on_bypass", info.id, roles(3))
                channels: Any = [SimpleNamespace(id=CHAT), SimpleNamespace(id=52)]
                await use("on_messages", info.id, "1.000", channels)
                assert (await use("on_voice", info.id, "0")).failed
                await use("on_voice", info.id, "30")
                for name in ("member_days", "account_days", "win_days"):
                    await use("on_days", info.id, name, "7")
                full = await use("set_match", info.id, "any")
                options = (await store.get(info.id)).options
                assert (options.messages, options.voice) == (1000, 30)
                assert options.message_channels == [CHAT, 52]
                assert options.any_of and options.tag and options.boosting
                assert not options.required_all  # there is only one role
                wanted = {f"gw:unneed:{info.id}:{name}" for name in views.REQUIREMENTS}
                assert wanted <= full.ids() and len(wanted) == 9
                assert "<#51>" in str(full.shown) and f"<@&{ROLE}>" in str(full.shown)

                # People can join for two days, and it ends in five.
                await use("on_time", info.id, "5d", join="2d")
                info = await store.get(info.id)
                assert (info.duration, info.options.wait) == (5 * 86_400, 3 * 86_400)
                form = (await use("edit", info.id, "time")).modal
                assert form[2][1]["component"]["value"] == "2d" and len(form[2]) == 4
                assert (await use("on_time", info.id, "1d", join="2d")).failed
                await use("save_default", info.id)
                assert not (await store.settings(GUILD)).defaults.wait

                # Whoever does not meet them sees what is missing, and can enter with one.
                started = await use("launch", info.id)
                assert f"gw:do:{info.id}:end" in started.ids() and len(sent) == 1
                who: Any = SimpleNamespace(
                    id=2**50, display_name="Ana", roles=[], joined_at=None
                )
                who.premium_since, who.user = None, None
                asked = await giveaways.enter(info.id, GUILD, who)
                rejected = str([item.to_dict() for item in asked])
                assert "❌" in rejected and f"gw:leave:{info.id}" not in rejected
                who.premium_since = "2026-01-01T00:00:00+00:00"
                asked = await giveaways.enter(info.id, GUILD, who)
                accepted = str([item.to_dict() for item in asked])
                assert f"gw:leave:{info.id}" in accepted

                info = await store.get(info.id)
                assert info.ends_at - info.closes_at == timedelta(days=3)
                assert not info.closed
                watched = await store.watched()
                assert watched.closing == {info.id: (GUILD, info.closes_at)}
                giveaways._watched, closes = watched, info.closes_at
                giveaways._recounts.clear()
                assert (
                    1 < giveaways._close_entries(closes - timedelta(seconds=9), ()) < 10
                )
                assert not giveaways._recounts
                giveaways._close_entries(closes, {GUILD})  # the module is off
                assert info.id not in giveaways._recounts
                for _ in range(2):  # the message is only updated once
                    giveaways._close_entries(closes, ())
                    assert giveaways._recounts.pop(info.id, None) in (0, None)
                assert giveaways._closed == {info.id: closes}
                await use("on_time", info.id, "3d", join="0")
                info = await store.get(info.id)
                assert info.closed and info.status == "running"
                button = views.giveaway_message(info)[-1].to_dict()["components"][0]
                assert button["disabled"]
                with pytest.raises(part("core.errors").GiveawayError):
                    await giveaways.enter(info.id, GUILD, who)
                await use("do", info.id, "pause")
                assert (await store.get(info.id)).closed
                await use("do", info.id, "resume")
                assert (await store.get(info.id)).closed
                await use("on_time", info.id, "3d", join="")
                info = await store.get(info.id)
                assert not info.closed and info.closes_at is None

                less = await use("unneed", info.id, "messages")
                assert f"gw:unneed:{info.id}:messages" not in less.ids()
                assert not (await store.get(info.id)).options.message_channels
                for name in views.REQUIREMENTS:
                    less = await use("unneed", info.id, name)
                assert not any(item.startswith("gw:unneed") for item in less.ids())

                quick = await use("on_create", "quick", "Nitro", "1h", "1")
                assert len(sent) == 2 and any("gw:do:" in i for i in quick.ids())
                assert (await use("on_create", "quick", "Nitro", "1h", "x")).failed
                for action in ("pause", "resume", "end", "cancel", "cancel!", "copy"):
                    await use("do", info.id, action)
                await use("settings")
                seen.extend([rejected, accepted, sent])
            everything = repr(seen)
            if locale != "en":
                texts = read(MODULE / "locales" / locale / "LC_MESSAGES/messages.po")
                left = [
                    key
                    for key, value in texts.items()
                    if key != value and len(key) > 9 and " " in key and "{" not in key
                ]
                assert [key for key in left if repr(key)[1:-1] in everything] == []
                assert texts["Add or change a requirement"] in everything
        finally:
            await giveaways.stop()
            # Unloading it would break the other tests that have imported its models.
            await part("main").teardown(bot)
            await Database.close()

    asyncio.run(main())

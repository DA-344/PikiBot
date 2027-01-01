"""
PikiBot Noncommercial License 1.1.0

(c) Copyright 2026-present, DA-344
"""

# Who can enter and who wins. Nothing here uses the database or Discord.
from __future__ import annotations

import math
import random
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

import rcrd

from .i18n import N_, tr, tr_count
from .options import CHOICES, Options

__all__ = (
    "Check",
    "Person",
    "chance",
    "check",
    "describe",
    "draw_order",
    "either",
    "passes",
    "snowflake_time",
)

# Predictable numbers would allow guessing the winner.
_random = random.SystemRandom()


def snowflake_time(value: int) -> datetime:
    """When something was created, according to its ID."""
    return datetime.fromtimestamp(((value >> 22) + 1_420_070_400_000) / 1000, UTC)


@dataclass(frozen=True)
class Person:
    """What has to be known about someone to decide if they can enter."""

    id: int
    name: str
    roles: frozenset[int]
    joined_at: datetime | None
    boosting: bool
    tag: bool = False
    """Whether they wear the tag of the server."""
    messages: int = 0
    voice: int = 0
    """Seconds in voice channels."""
    last_win: datetime | None = None

    @classmethod
    def from_member(
        cls,
        member: rcrd.Member,
        guild_id: int,
        *,
        messages: int = 0,
        voice: int = 0,
        last_win: datetime | None = None,
    ) -> Person:
        worn = member.user.primary_guild if member.user is not None else None
        return cls(
            id=member.id,
            name=member.display_name,
            roles=frozenset(member.roles),
            joined_at=datetime.fromisoformat(member.joined_at)
            if member.joined_at
            else None,
            boosting=member.premium_since is not None,
            tag=worn is not None
            and bool(worn.identity_enabled)
            and worn.identity_guild_id == guild_id,
            messages=messages,
            voice=voice,
            last_win=last_win,
        )


@dataclass(frozen=True)
class Check:
    """A requirement, and whether someone meets it."""

    text: str
    ok: bool
    detail: str = ""
    always: bool = True
    """Whether it is needed even if someone meets another one."""


def either(mentions: Sequence[str], *, every: bool = False) -> str:
    """Write a list, like ``A, B or C``."""
    if len(mentions) < 2:
        return "".join(mentions)
    return tr(
        N_("{items} and {last}") if every else N_("{items} or {last}"),
        items=", ".join(mentions[:-1]),
        last=mentions[-1],
    )


def _roles(roles: Sequence[int], *, every: bool = False) -> str:
    return either([f"<@&{role}>" for role in roles], every=every)


def check(
    options: Options, person: Person, *, now: datetime | None = None
) -> list[Check]:
    """Compare someone with every requirement, in the order they are shown."""
    now = now or datetime.now(UTC)
    if person.roles & set(options.bypass_roles):
        return []

    def days(since: datetime | None, amount: int) -> tuple[bool, str]:
        if since is None:
            return False, ""
        end = since + timedelta(days=amount)
        if end <= now:
            return True, ""
        return False, tr("you can enter {when}", when=f"<t:{int(end.timestamp())}:R>")

    def amount(found: int, needed: int) -> tuple[bool, str]:
        ok = found >= needed
        return ok, "" if ok else tr("you have {n}", n=f"{found:,}")

    def test(name: str) -> tuple[bool, str]:
        match name:
            case "required_roles":
                every = all if options.required_all else any
                return every(r in person.roles for r in options.required_roles), ""
            case "blocked_roles":
                return not person.roles & set(options.blocked_roles), ""
            case "boosting":
                return person.boosting, ""
            case "tag":
                return person.tag, ""
            case "messages":
                return amount(person.messages, options.messages)
            case "voice":
                return amount(person.voice // 60, options.voice)
            case "member_days":
                return days(person.joined_at, options.member_days)
            case "account_days":
                return days(snowflake_time(person.id), options.account_days)
            case "win_days":
                if person.last_win is None:
                    return True, ""
                return days(person.last_win, options.win_days)
        raise ValueError(name)

    return [
        Check(text, *test(name), always=name not in CHOICES or not options.any_of)
        for name, text in describe(options).items()
    ]


def passes(checks: Sequence[Check]) -> bool:
    """Whether someone can enter."""
    choices = [item.ok for item in checks if not item.always]
    return all(item.ok for item in checks if item.always) and (
        not choices or any(choices)
    )


def describe(options: Options) -> dict[str, str]:
    """Describe every requirement, by the name of its option. They continue “you have to…”."""
    found = {}
    if options.required_roles:
        roles = _roles(options.required_roles, every=options.required_all)
        found["required_roles"] = tr("Have {roles}", roles=roles)
    if options.boosting:
        found["boosting"] = tr("Be boosting this server")
    if options.tag:
        found["tag"] = tr("Wear the tag of this server")
    if options.messages and options.message_channels:
        found["messages"] = tr(
            N_("Send {n} message in {channels} since the giveaway started")
            if options.messages == 1
            else N_("Send {n} messages in {channels} since the giveaway started"),
            n=f"{options.messages:,}",
            channels=either([f"<#{channel}>" for channel in options.message_channels]),
        )
    elif options.messages:
        found["messages"] = tr_count(
            options.messages,
            N_("Send {n} message in this server since the giveaway started"),
            N_("Send {n} messages in this server since the giveaway started"),
        )
    if options.voice:
        found["voice"] = tr_count(
            options.voice,
            N_("Spend {n} minute with others in voice since the giveaway started"),
            N_("Spend {n} minutes with others in voice since the giveaway started"),
        )
    if options.member_days:
        found["member_days"] = tr_count(
            options.member_days,
            N_("Be in this server for {n} day"),
            N_("Be in this server for {n} days"),
        )
    if options.blocked_roles:
        found["blocked_roles"] = tr(
            "Not have {roles}", roles=_roles(options.blocked_roles)
        )
    if options.account_days:
        found["account_days"] = tr_count(
            options.account_days,
            N_("Have a Discord account that is {n} day old"),
            N_("Have a Discord account that is {n} days old"),
        )
    if options.win_days:
        found["win_days"] = tr_count(
            options.win_days,
            N_("Not have won here in the last {n} day"),
            N_("Not have won here in the last {n} days"),
        )
    return found


def draw_order(tickets: Mapping[int, int]) -> list[int]:
    """Shuffle people so that each one is as likely to go first as the tickets they have.

    The first ones are the winners, and the next ones replace whoever cannot win. This is the method
    of Efraimidis and Spirakis, which is equal to taking tickets out of a bag one at a time and
    ignoring the ones of whoever was already chosen.
    """
    return sorted(
        tickets,
        key=lambda user: -math.log(1 - _random.random()) / max(1, tickets[user]),
    )


def chance(tickets: int, total: int, people: int, winners: int) -> float:
    """Estimate how likely someone is to win, from 0 to 1."""
    if people <= winners:
        return 1.0
    return 1 - (1 - tickets / max(total, tickets)) ** winners

"""
PikiBot Noncommercial License 1.1.0

(c) Copyright 2026-present, DA-344
"""

# Who can enter and who wins. Nothing here uses the database or Discord.
from __future__ import annotations

import math
import random
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

import rcrd

from .options import Options

__all__ = (
    "Check",
    "Person",
    "chance",
    "check",
    "describe",
    "draw_order",
    "plural",
    "snowflake_time",
)

# Predictable numbers would allow guessing the winner.
_random = random.SystemRandom()


def snowflake_time(value: int) -> datetime:
    """When something was created, according to its ID."""
    return datetime.fromtimestamp(((value >> 22) + 1_420_070_400_000) / 1000, UTC)


def plural(amount: int, name: str) -> str:
    """Write an amount, like ``1,200 messages``."""
    return f"{amount:,} {name}{'' if amount == 1 else 's'}"


@dataclass(frozen=True)
class Person:
    """What has to be known about someone to decide if they can enter."""

    id: int
    name: str
    roles: frozenset[int]
    joined_at: datetime | None
    boosting: bool
    messages: int = 0
    last_win: datetime | None = None

    @classmethod
    def from_member(
        cls, member: rcrd.Member, *, messages: int = 0, last_win: datetime | None = None
    ) -> Person:
        return cls(
            id=member.id,
            name=member.display_name,
            roles=frozenset(member.roles),
            joined_at=datetime.fromisoformat(member.joined_at)
            if member.joined_at
            else None,
            boosting=member.premium_since is not None,
            messages=messages,
            last_win=last_win,
        )


@dataclass(frozen=True)
class Check:
    """A requirement, and whether someone meets it."""

    text: str
    ok: bool
    detail: str = ""


def _mentions(roles: list[int], word: str) -> str:
    names = [f"<@&{role}>" for role in roles]
    if len(names) < 2:
        return "".join(names)
    return f"{', '.join(names[:-1])} {word} {names[-1]}"


def _missing(since: datetime | None, days: int, now: datetime) -> str:
    """When someone will have been here for enough days."""
    if since is None:
        return ""
    return f"you can enter <t:{int((since + timedelta(days=days)).timestamp())}:R>"


def check(
    options: Options, person: Person, *, now: datetime | None = None
) -> list[Check]:
    """Compare someone with every requirement, in the order they are shown."""
    now = now or datetime.now(UTC)
    if person.roles & set(options.bypass_roles):
        return []
    checks: list[Check] = []

    def days(text: str, since: datetime | None, amount: int) -> None:
        ok = since is not None and now - since >= timedelta(days=amount)
        checks.append(Check(text, ok, "" if ok else _missing(since, amount, now)))

    texts = iter(describe(options))
    if options.required_roles:
        test = all if options.required_all else any
        ok = test(role in person.roles for role in options.required_roles)
        checks.append(Check(next(texts), ok))
    if options.blocked_roles:
        checks.append(Check(next(texts), not person.roles & set(options.blocked_roles)))
    if options.boosting:
        checks.append(Check(next(texts), person.boosting))
    if options.messages:
        ok = person.messages >= options.messages
        checks.append(
            Check(next(texts), ok, "" if ok else f"you have {person.messages:,}")
        )
    if options.member_days:
        days(next(texts), person.joined_at, options.member_days)
    if options.account_days:
        days(next(texts), snowflake_time(person.id), options.account_days)
    if options.win_days:
        text = next(texts)
        if person.last_win is None:
            checks.append(Check(text, True))
        else:
            days(text, person.last_win, options.win_days)
    return checks


def describe(options: Options) -> list[str]:
    """Describe every requirement, for the message of the giveaway."""
    lines = []
    if options.required_roles:
        word = "and" if options.required_all else "or"
        lines.append(f"Have {_mentions(options.required_roles, word)}")
    if options.blocked_roles:
        lines.append(f"Not have {_mentions(options.blocked_roles, 'or')}")
    if options.boosting:
        lines.append("Be boosting this server")
    if options.messages:
        lines.append(
            f"Send {plural(options.messages, 'message')} in this server since the giveaway started"
        )
    if options.member_days:
        lines.append(f"Be in this server for {plural(options.member_days, 'day')}")
    if options.account_days:
        lines.append(
            f"Have a Discord account that is {plural(options.account_days, 'day')} old"
        )
    if options.win_days:
        lines.append(f"Not have won here in the last {plural(options.win_days, 'day')}")
    return lines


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

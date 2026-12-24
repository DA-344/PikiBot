"""
PikiBot Noncommercial License 1.1.0

(c) Copyright 2026-present, DA-344
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from PikiBot.API import EventVariable

from .store import Status

if TYPE_CHECKING:
    from PikiBot.API import AutomationEvent, Bot

    from .runtime import SupportDesk

REQUESTER_LEFT = """\
automation requester_left:
    description: "When someone with an open ticket leaves the server, it is written in the history of the ticket."
    trigger:
        on member leave:
            notify(user: member::id)
"""

EVENTS = {
    Status.OPEN: ("ticket open", "A ticket is opened"),
    Status.ESCALATED: ("ticket escalate", "A ticket is escalated"),
    Status.RESOLVED: ("ticket resolve", "A ticket is resolved"),
    Status.CLOSED: ("ticket close", "A ticket is closed"),
}
"""The event of each status. Their member is always who opened the ticket."""

# What the ticket is about is private, so the automations cannot repeat it in a public channel.
VARIABLES = {
    "ticket::number": EventVariable("The number of the ticket", 12),
    "ticket::department": EventVariable("The department of the ticket", "Help"),
    "ticket::priority": EventVariable("The priority of the ticket", "normal"),
}


def register(bot: Bot, desk: SupportDesk) -> dict[Status, AutomationEvent]:
    bot.automations.register(REQUESTER_LEFT, desk.requester_left)
    return {
        status: bot.automations.register_event(name, label, VARIABLES)
        for status, (name, label) in EVENTS.items()
    }

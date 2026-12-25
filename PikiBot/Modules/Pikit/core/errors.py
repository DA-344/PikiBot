"""
PikiBot Noncommercial License 1.1.0

(c) Copyright 2026-present, DA-344
"""

# What the bot answers when something cannot be done. The database only has the code, and the
# dashboard writes it in the language of whoever asked.
from __future__ import annotations

__all__ = ("ERRORS", "PikitError")

ERRORS = {
    "invalid": "The changes are not valid.",
    "empty": "There is nothing to change.",
    "nothing_left": "The server is already like that.",
    "locks_bot": "I would lose control of the server, or of one of its channels.",
    "locks_you": "You would lose control of the server, or of one of its channels.",
    "confirm": "Giving Administrator, or deleting something, has to be confirmed.",
    "bitrate": "The server needs more boosts for that sound quality.",
    "unavailable": "Discord has not unlocked that in this server.",
    "limit": "Discord does not allow that many roles, channels or AutoMod rules.",
    "rule": "An AutoMod rule needs something to look for and something to do.",
    "onboarding": "The onboarding needs 7 default channels, and everyone has to be able to write in 5 of them.",
    "answers": "Each answer of the onboarding has to give a role or a channel.",
    "community": "A community needs a verification level, and to check the files of everyone.",
    "time": "Choose a moment in the next 90 days.",
    "late": "I was not available at that time, and I did not want to do it by surprise later.",
    "no_template": "That template does not exist.",
    "nothing_here": "Nothing of it can be used in this server.",
    "too_big": "There are too many changes for a single proposal.",
    "unknown": "Discord did not answer, and I cannot tell if something was created. Have a look before going on.",
    "needs_approval": "It needs more approvals.",
    "changes_asked": "Someone asked for changes in this version.",
    "not_reviewer": "You cannot review proposals in this server.",
    "own": "You cannot approve your own proposal.",
    "say_why": "Say what has to change.",
    "conflict": "Someone changed the same thing in Discord.",
    "gone": "Something that has to be changed was deleted.",
    "locked": "I do not have permission to change it.",
    "no_permission": "You cannot do these changes yourself in Discord, so I cannot do them for you.",
    "not_member": "You are not in the server.",
    "edited": "Someone edited the proposal.",
    "status": "The proposal does not allow that anymore.",
    "missing": "That proposal does not exist.",
    "busy": "Another proposal is being applied.",
    "module_off": "Pikit was turned off.",
    "too_many": "There are too many open proposals.",
    "too_many_versions": "The proposal has too many versions.",
    "rejected": "Discord did not accept the change.",
    "unanswered": "It took too long.",
    "failed": "Something went wrong.",
}


class PikitError(Exception):
    """Something the user has to know. Its message is one of the codes of :data:`ERRORS`."""

    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code

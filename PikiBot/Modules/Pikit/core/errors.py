"""
PikiBot Noncommercial License 1.1.0

(c) Copyright 2026-present, DA-344
"""

# What the bot answers when something cannot be done. The database only has the code, and the
# dashboard writes it in the language of whoever asked.
from __future__ import annotations

from .i18n import N_

__all__ = ("ERRORS", "PikitError")

ERRORS = {
    "invalid": N_("The changes are not valid."),
    "empty": N_("There is nothing to change."),
    "nothing_left": N_("The server is already like that."),
    "locks_bot": N_("I would lose control of the server, or of one of its channels."),
    "locks_you": N_("You would lose control of the server, or of one of its channels."),
    "confirm": N_("Giving Administrator, or deleting something, has to be confirmed."),
    "bitrate": N_("The server needs more boosts for that sound quality."),
    "unavailable": N_("Discord has not unlocked that in this server."),
    "limit": N_("Discord does not allow that many roles, channels or AutoMod rules."),
    "rule": N_("An AutoMod rule needs something to look for and something to do."),
    "onboarding": N_(
        "The onboarding needs 7 default channels, and everyone has to be able to write in 5 of them."
    ),
    "answers": N_("Each answer of the onboarding has to give a role or a channel."),
    "community": N_(
        "A community needs a verification level, and to check the files of everyone."
    ),
    "time": N_("Choose a moment in the next 90 days."),
    "late": N_(
        "I was not available at that time, and I did not want to do it by surprise later."
    ),
    "no_template": N_("That template does not exist."),
    "nothing_here": N_("Nothing of it can be used in this server."),
    "too_big": N_("There are too many changes for a single proposal."),
    "unknown": N_(
        "Discord did not answer, and I cannot tell if something was created. Have a look before going on."
    ),
    "needs_approval": N_("It needs more approvals."),
    "changes_asked": N_("Someone asked for changes in this version."),
    "not_reviewer": N_("You cannot review proposals in this server."),
    "own": N_("You cannot approve your own proposal."),
    "say_why": N_("Say what has to change."),
    "conflict": N_("Someone changed the same thing in Discord."),
    "gone": N_("Something that has to be changed was deleted."),
    "locked": N_("I do not have permission to change it."),
    "no_permission": N_(
        "You cannot do these changes yourself in Discord, so I cannot do them for you."
    ),
    "not_member": N_("You are not in the server."),
    "edited": N_("Someone edited the proposal."),
    "status": N_("The proposal does not allow that anymore."),
    "missing": N_("That proposal does not exist."),
    "busy": N_("Another proposal is being applied."),
    "module_off": N_("Pikit was turned off."),
    "too_many": N_("There are too many open proposals."),
    "too_many_versions": N_("The proposal has too many versions."),
    "rejected": N_("Discord did not accept the change."),
    "unanswered": N_("It took too long."),
    "failed": N_("Something went wrong."),
}


class PikitError(Exception):
    """Something the user has to know. Its message is one of the codes of :data:`ERRORS`."""

    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code

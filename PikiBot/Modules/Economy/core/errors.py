"""
PikiBot Noncommercial License 1.1.0

(c) Copyright 2026-present, DA-344
"""

from __future__ import annotations

from collections.abc import Sequence

from .i18n import tr

__all__ = (
    "DuplicateOperation",
    "EconomyError",
    "InsufficientFunds",
    "InsufficientStock",
    "InvalidInput",
    "NoEconomy",
    "NotCitizen",
    "NotFound",
    "PermissionDenied",
    "PolicyDenied",
    "PolicyValidationError",
)


class EconomyError(Exception):
    """A business-rule error whose message is suitable for display to the user."""


class NotFound(EconomyError):
    """The requested entity does not exist."""


class NoEconomy(NotFound):
    """The server does not have an economy yet."""


class NotCitizen(NotFound):
    """The user has not joined the economy of the server."""


class PermissionDenied(EconomyError):
    """The actor is not authorized to perform this action."""


class InvalidInput(EconomyError):
    """The supplied input is invalid."""


class InsufficientFunds(EconomyError):
    """The source account has insufficient funds."""


class InsufficientStock(EconomyError):
    """There is not enough stock available."""


class DuplicateOperation(EconomyError):
    """The operation has already been processed (the idempotency key was repeated)."""


class PolicyDenied(EconomyError):
    """An active policy prevents this operation."""


class PolicyValidationError(EconomyError):
    """The policy definition is invalid."""

    def __init__(self, errors: Sequence[str]) -> None:
        self.errors: list[str] = list(errors)
        super().__init__(
            tr("Invalid policy:\n") + "\n".join(f"- {e}" for e in self.errors)
        )

"""
PikiBot Noncommercial License 1.1.0

(c) Copyright 2026-present, DA-344
"""

from __future__ import annotations

from collections.abc import Sequence

__all__ = (
    "DuplicateOperation",
    "EconomyError",
    "InsufficientFunds",
    "InsufficientStock",
    "InvalidInput",
    "NotFound",
    "PermissionDenied",
    "PolicyDenied",
    "PolicyValidationError",
)


class EconomyError(Exception):
    """Error de reglas de negocio. Su mensaje es apto para mostrarse al usuario."""


class NotFound(EconomyError):
    """La entidad solicitada no existe."""


class PermissionDenied(EconomyError):
    """El actor no tiene competencia para la acción."""


class InvalidInput(EconomyError):
    """Datos de entrada inválidos."""


class InsufficientFunds(EconomyError):
    """La cuenta de origen no tiene fondos suficientes."""


class InsufficientStock(EconomyError):
    """No hay existencias suficientes."""


class DuplicateOperation(EconomyError):
    """La operación ya fue procesada (clave de idempotencia repetida)."""


class PolicyDenied(EconomyError):
    """Una política vigente impide la operación."""


class PolicyValidationError(EconomyError):
    """La definición de una política no es válida."""

    def __init__(self, errors: Sequence[str]) -> None:
        self.errors: list[str] = list(errors)
        super().__init__("Política inválida:\n" + "\n".join(f"- {e}" for e in self.errors))

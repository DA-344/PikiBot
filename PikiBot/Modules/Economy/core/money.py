"""
PikiBot Noncommercial License 1.1.0

(c) Copyright 2026-present, DA-344
"""

from __future__ import annotations

from decimal import ROUND_HALF_EVEN, Decimal, InvalidOperation

from .errors import InvalidInput

__all__ = ("format_money", "from_minor", "parse_decimal", "quantize", "to_minor")


def parse_decimal(text: str | int | Decimal) -> Decimal:
    """Convierte texto a ``Decimal`` finito. Acepta ``,`` como decimal si no hay ``.``."""
    if isinstance(text, Decimal):
        value = text
    else:
        raw = str(text).strip().replace("_", "")
        if "," in raw and "." not in raw:
            raw = raw.replace(",", ".")
        try:
            value = Decimal(raw)
        except InvalidOperation:
            raise InvalidInput(f"`{text}` no es un número válido.") from None
    if not value.is_finite():
        raise InvalidInput("El número debe ser finito.")
    return value


def to_minor(text: str | int | Decimal, decimals: int) -> int:
    """Importe en unidades mayores -> entero en unidades menores. No redondea en silencio."""
    scaled = parse_decimal(text).scaleb(decimals)
    if scaled != scaled.to_integral_value():
        raise InvalidInput(f"La moneda admite como máximo {decimals} decimales.")
    return int(scaled)


def from_minor(amount: int, decimals: int) -> Decimal:
    return Decimal(amount).scaleb(-decimals)


def quantize(value: Decimal, rounding: str = ROUND_HALF_EVEN) -> int:
    """Redondea un ``Decimal`` a entero (por defecto, redondeo bancario)."""
    return int(value.quantize(Decimal(1), rounding=rounding))


def format_money(amount: int, symbol: str, decimals: int) -> str:
    sign = "-" if amount < 0 else ""
    return f"{sign}{symbol}{abs(from_minor(amount, decimals)):,.{decimals}f}"

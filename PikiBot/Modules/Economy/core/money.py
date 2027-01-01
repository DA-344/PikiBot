"""
PikiBot Noncommercial License 1.1.0

(c) Copyright 2026-present, DA-344
"""

from __future__ import annotations

from decimal import ROUND_HALF_EVEN, Decimal, InvalidOperation

from .errors import InvalidInput
from .i18n import tr

__all__ = ("format_money", "from_minor", "parse_decimal", "quantize", "to_minor")


def parse_decimal(text: str | int | Decimal) -> Decimal:
    """Parse text as a finite ``Decimal``. Accept ``,`` as the decimal separator when no ``.`` is present."""
    if isinstance(text, Decimal):
        value = text
    else:
        raw = str(text).strip().replace("_", "")
        if "," in raw and "." not in raw:
            raw = raw.replace(",", ".")
        try:
            value = Decimal(raw)
        except InvalidOperation:
            raise InvalidInput(
                tr("`{text}` is not a valid number.", text=text)
            ) from None
    if not value.is_finite():
        raise InvalidInput(tr("The number must be finite."))
    return value


def to_minor(text: str | int | Decimal, decimals: int) -> int:
    """Convert a major-unit amount to an integer number of minor units without silently rounding."""
    scaled = parse_decimal(text).scaleb(decimals)
    if scaled != scaled.to_integral_value():
        raise InvalidInput(
            tr(
                "The currency allows at most {decimals} decimal places.",
                decimals=decimals,
            )
        )
    return int(scaled)


def from_minor(amount: int, decimals: int) -> Decimal:
    return Decimal(amount).scaleb(-decimals)


def quantize(value: Decimal, rounding: str = ROUND_HALF_EVEN) -> int:
    """Round a ``Decimal`` to an integer (banker's rounding by default)."""
    return int(value.quantize(Decimal(1), rounding=rounding))


def format_money(amount: int, symbol: str, decimals: int) -> str:
    sign = "-" if amount < 0 else ""
    return f"{sign}{symbol}{abs(from_minor(amount, decimals)):,.{decimals}f}"

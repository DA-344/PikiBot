"""
PikiBot Noncommercial License 1.1.0

(c) Copyright 2026-present, DA-344
"""

from __future__ import annotations

from decimal import Decimal

import msgspec

__all__ = ("EconomySettings",)


class EconomySettings(msgspec.Struct):
    """Platform-wide module settings (country-specific settings are *decrees*; see ``core/rules.py``).

    To change them, edit ``SETTINGS`` in ``main.py``. No attributes are read from or added to the bot.
    """

    default_cycle_seconds: int = 86_400
    min_cycle_seconds: int = 3_600
    max_cycle_seconds: int = 7 * 86_400
    max_catchup_cycles: int = 7
    tick_seconds: int = 60

    max_mint_major_per_cycle: int = 100_000
    starting_treasury_major: int = 10_000
    max_active_policies: int = 50

    credit_multiplier: Decimal = Decimal("4")
    credit_window_cycles: int = 7
    loan_base_rate: Decimal = Decimal("0.02")
    loan_risk_premium: Decimal = Decimal("0.03")
    loan_max_installments: int = 30
    loan_reserve_cap: Decimal = Decimal("0.25")
    loan_default_after_missed: int = 3
    loan_restructure_penalty: Decimal = Decimal("0.01")

    trade_requires_port: bool = False
    freight_discount_per_project: Decimal = Decimal("0.01")
    max_fx_change: Decimal = Decimal("0.05")
    fx_change_interval_seconds: int = 86_400

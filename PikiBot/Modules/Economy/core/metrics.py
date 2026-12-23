"""
PikiBot Noncommercial License 1.1.0

(c) Copyright 2026-present, DA-344
"""

# Pure statistical formulas (no database access): price indices, GDP, inequality, and fraud signals.

from __future__ import annotations

from collections.abc import Iterable, Mapping, Sequence
from decimal import Decimal

from .catalog import Recipe

__all__ = (
    "find_concentration",
    "find_reciprocal",
    "gini",
    "price_index_step",
    "top_share",
    "value_added",
)


def price_index_step(
    now: Mapping[str, int], prev: Mapping[str, int], weights: Mapping[str, int]
) -> Decimal:
    """Chained Laspeyres price ratio between two cycles: Σ w·p_t / Σ w·p_{t-1} for goods priced in both."""
    num = den = Decimal(0)
    for good, weight in weights.items():
        if now.get(good, 0) > 0 and prev.get(good, 0) > 0:
            num += Decimal(weight) * now[good]
            den += Decimal(weight) * prev[good]
    return num / den if den else Decimal(1)


def value_added(recipe: Recipe, runs: int, prices: Mapping[str, int]) -> int:
    """Value added by ``runs`` production runs: outputs − inputs at reference prices (avoids double-counting intermediates)."""
    out = sum(q * prices.get(g, 0) for g, q in recipe.outputs.items())
    inp = sum(q * prices.get(g, 0) for g, q in recipe.inputs.items())
    return (out - inp) * runs


def gini(values: Sequence[int]) -> Decimal:
    """Gini coefficient (0 = perfect equality, approaching 1 = maximum inequality)."""
    xs = sorted(v for v in values if v >= 0)
    n, total = len(xs), sum(xs)
    if n == 0 or total == 0:
        return Decimal(0)
    weighted = sum((i + 1) * x for i, x in enumerate(xs))
    return Decimal(2 * weighted) / Decimal(n * total) - Decimal(n + 1) / Decimal(n)


def top_share(values: Sequence[int], fraction: Decimal = Decimal("0.1")) -> Decimal:
    xs = sorted(values, reverse=True)
    total = sum(xs)
    if not xs or total <= 0:
        return Decimal(0)
    k = max(1, int(len(xs) * fraction))
    return Decimal(sum(xs[:k])) / Decimal(total)


def find_reciprocal(
    trades: Iterable[tuple[int, int, int]],
) -> list[tuple[int, int, int]]:
    """Find pairs (A→B and B→A) trading the same good in one cycle, a signal of circular trading. ``trades``: (buyer, seller, good)."""
    seen = set(trades)
    return sorted(
        {(min(b, s), max(b, s), g) for b, s, g in seen if (s, b, g) in seen and b != s}
    )


def find_concentration(
    pair_counts: Mapping[tuple[int, int], int],
    seller_totals: Mapping[int, int],
    *,
    min_trades: int = 5,
    share: Decimal = Decimal("0.8"),
) -> list[tuple[int, int, int]]:
    """Find sellers whose sales depend mostly on one buyer, subject to a minimum number of transactions."""
    out = []
    for (buyer, seller), n in pair_counts.items():
        total = seller_totals.get(seller, 0)
        if n >= min_trades and total > 0 and Decimal(n) / Decimal(total) >= share:
            out.append((buyer, seller, n))
    return sorted(out)

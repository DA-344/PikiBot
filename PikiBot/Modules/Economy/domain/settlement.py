"""
PikiBot Noncommercial License 1.1.0

(c) Copyright 2026-present, DA-344
"""

from __future__ import annotations

from sqlalchemy.ext.asyncio import AsyncSession

from ..core.enums import ChargeBearer, LedgerEntryKind, PolicyEffect, PolicyScope
from ..core.errors import PolicyDenied
from ..core.i18n import tr
from ..core.ledger import Ledger, Leg, PostResult
from ..core.policy_engine import Evaluation
from ..core.policy_store import log_application

__all__ = ("require_allowed", "settle")


def require_allowed(ev: Evaluation) -> None:
    if not ev.allowed:
        raise PolicyDenied(
            tr("Operation not allowed:\n") + "\n".join(f"- {d}" for d in ev.denials)
        )


async def settle(
    session: AsyncSession,
    *,
    kind: LedgerEntryKind | str,
    scope: PolicyScope | str,
    payer: int,
    payee: int,
    treasury: int,
    amount: int,
    ev: Evaluation,
    subsidy_to: int | None,
    key: str | None,
    actor_id: int | None = None,
    ref_type: str | None = None,
    ref_id: int | None = None,
    memo: str | None = None,
) -> PostResult:
    """Settle a payment by applying policy results in one atomic operation.

    * ``payer`` pays ``amount`` to ``payee``.
    * Charges borne by the recipient (payee) are transferred from the recipient to the treasury; charges borne by the payer are added to the payment.
    * Subsidies come from the treasury and are limited by its available balance (no money is created).
    """
    require_allowed(ev)
    kind = LedgerEntryKind(kind)
    legs = [Leg(amount, kind, payer, payee, ref_type, ref_id, memo)]
    payee_cost = 0
    for c in ev.charges:
        if c.kind is PolicyEffect.SUBSIDY:
            continue
        if c.borne_by is ChargeBearer.PAYEE:
            payee_cost += c.amount
            legs.append(
                Leg(
                    c.amount,
                    LedgerEntryKind(c.kind.value),
                    payee,
                    treasury,
                    "policy",
                    c.policy_id,
                    c.label,
                )
            )
        else:
            legs.append(
                Leg(
                    c.amount,
                    LedgerEntryKind(c.kind.value),
                    payer,
                    treasury,
                    "policy",
                    c.policy_id,
                    c.label,
                )
            )
    if payee_cost > amount:
        raise PolicyDenied(
            tr("Charges assigned to the recipient exceed the transaction amount.")
        )
    if subsidy_to is not None:
        available = await Ledger.balance(session, treasury)
        for c in ev.charges:
            if c.kind is PolicyEffect.SUBSIDY and available > 0:
                paid = min(c.amount, available)
                available -= paid
                legs.append(
                    Leg(
                        paid,
                        LedgerEntryKind.SUBSIDY,
                        treasury,
                        subsidy_to,
                        "policy",
                        c.policy_id,
                        c.label,
                    )
                )
    result = await Ledger.post(session, kind, legs, key=key, actor_id=actor_id)
    if result.created:
        await log_application(session, result.operation_id, scope, ev)
    return result

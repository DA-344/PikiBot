"""
PikiBot Noncommercial License 1.1.0

(c) Copyright 2026-present, DA-344
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Sequence
from datetime import datetime
from typing import Any

import msgspec
from sqlalchemy import or_, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from .dbutil import bigsum
from .enums import AccountKind, LedgerEntryKind
from .errors import DuplicateOperation, InsufficientFunds, InvalidInput
from .i18n import tr
from .models import Account, LedgerEntry, Operation
from .schemas import OpMeta

__all__ = ("HistoryRow", "Ledger", "Leg", "PostResult")


class Leg(msgspec.Struct, frozen=True):
    """A movement. ``from_id=None`` is production (``mint``); ``to_id=None`` is money taking (``burn``)."""

    amount: int
    kind: LedgerEntryKind
    from_id: int | None
    to_id: int | None
    ref_type: str | None = None
    ref_id: int | None = None
    memo: str | None = None

    def __post_init__(self) -> None:
        object.__setattr__(self, "kind", LedgerEntryKind(self.kind))


class PostResult(msgspec.Struct, frozen=True):
    operation_id: int
    created: bool


class HistoryRow(msgspec.Struct, frozen=True):
    id: int
    kind: LedgerEntryKind
    signed_amount: int
    memo: str | None
    created_at: datetime


class Ledger:
    @staticmethod
    async def find_account(
        session: AsyncSession,
        owner_kind: AccountKind | str,
        owner_id: int,
        currency_id: int,
    ) -> int | None:
        owner_kind = AccountKind(owner_kind)
        stmt = select(Account.id)
        if owner_kind is AccountKind.CITIZEN:
            stmt = stmt.where(Account.citizen_id == owner_id)
        elif owner_kind is AccountKind.COMPANY:
            stmt = stmt.where(Account.company_id == owner_id)
        else:
            stmt = stmt.where(
                Account.kind == owner_kind.value, Account.currency_id == currency_id
            )
        return (await session.execute(stmt)).scalar_one_or_none()

    @staticmethod
    async def ensure_account(
        session: AsyncSession,
        *,
        country_id: int,
        currency_id: int,
        owner_kind: AccountKind | str,
        owner_id: int,
        allow_negative: bool = False,
    ) -> int:
        owner_kind = AccountKind(owner_kind)
        found = await Ledger.find_account(session, owner_kind, owner_id, currency_id)
        if found is not None:
            return found
        try:
            async with session.begin_nested():
                acc = Account(
                    country_id=country_id,
                    currency_id=currency_id,
                    kind=owner_kind.value,
                    citizen_id=owner_id if owner_kind is AccountKind.CITIZEN else None,
                    company_id=owner_id if owner_kind is AccountKind.COMPANY else None,
                    allow_negative=allow_negative,
                )
                session.add(acc)
                await session.flush()
                return acc.id
        except IntegrityError:
            found = await Ledger.find_account(
                session, owner_kind, owner_id, currency_id
            )
            if found is None:
                raise
            return found

    @staticmethod
    async def balance(session: AsyncSession, account_id: int) -> int:
        return (
            await session.execute(
                select(Account.balance).where(Account.id == account_id)
            )
        ).scalar_one()

    @staticmethod
    async def post(
        session: AsyncSession,
        kind: LedgerEntryKind | str,
        legs: Sequence[Leg],
        *,
        key: str | None = None,
        actor_id: int | None = None,
        reason: str | None = None,
    ) -> PostResult:
        kind = LedgerEntryKind(kind)
        if not legs:
            raise InvalidInput(
                tr("An operation must contain at least one ledger entry.")
            )
        if key:
            existing = (
                await session.execute(select(Operation.id).where(Operation.key == key))
            ).scalar_one_or_none()
            if existing is not None:
                return PostResult(existing, False)

        ids = {i for leg in legs for i in (leg.from_id, leg.to_id) if i is not None}
        rows = (
            await session.execute(
                select(Account.id, Account.currency_id).where(Account.id.in_(ids))
            )
        ).all()
        currency_of = {r[0]: r[1] for r in rows}
        if len(currency_of) != len(ids):
            raise InvalidInput(tr("Account not found."))

        resolved: list[tuple[Leg, int]] = []
        for leg in legs:
            if (
                isinstance(leg.amount, bool)
                or not isinstance(leg.amount, int)
                or leg.amount <= 0
            ):
                raise InvalidInput(tr("Ledger amounts must be positive integers."))
            if leg.from_id is None and leg.to_id is None:
                raise InvalidInput(
                    tr("A ledger entry must have a source or destination account.")
                )
            if leg.from_id == leg.to_id:
                raise InvalidInput(
                    tr("The source and destination accounts must be different.")
                )
            if (leg.from_id is None) != (leg.kind is LedgerEntryKind.MINT) or (
                leg.to_id is None
            ) != (leg.kind is LedgerEntryKind.BURN):
                raise InvalidInput(
                    tr(
                        "Only `mint` entries may omit a source, and only `burn` entries may omit a destination."
                    )
                )
            cur_from = currency_of.get(leg.from_id) if leg.from_id is not None else None
            cur_to = currency_of.get(leg.to_id) if leg.to_id is not None else None
            if cur_from is not None and cur_to is not None and cur_from != cur_to:
                raise InvalidInput(
                    tr(
                        "A ledger operation cannot mix currencies; use a currency exchange settlement."
                    )
                )
            resolved.append((leg, cur_from if cur_from is not None else cur_to))  # ty: ignore[invalid-argument-type]

        op = Operation(
            key=key,
            kind=kind.value,
            actor_id=actor_id,
            meta=OpMeta(reason=reason) if reason else None,
        )
        try:
            async with session.begin_nested():
                session.add(op)
                await session.flush()
        except IntegrityError:
            raise DuplicateOperation(
                tr("This operation has already been processed.")
            ) from None

        credits: Counter[int] = Counter()
        debits: Counter[int] = Counter()
        for leg, currency_id in resolved:
            session.add(
                LedgerEntry(
                    operation_id=op.id,
                    kind=leg.kind.value,
                    amount=leg.amount,
                    currency_id=currency_id,
                    from_account_id=leg.from_id,
                    to_account_id=leg.to_id,
                    ref_type=leg.ref_type,
                    ref_id=leg.ref_id,
                    memo=leg.memo[:200] if leg.memo else None,
                )
            )
            if leg.to_id is not None:
                credits[leg.to_id] += leg.amount
            if leg.from_id is not None:
                debits[leg.from_id] += leg.amount
        await session.flush()

        # Lock rows in ID order (PostgreSQL): concurrent operations may touch the same accounts.
        # cannot deadlock. SQLite ignores FOR UPDATE.
        await session.execute(
            select(Account.id)
            .where(Account.id.in_(list(ids)))
            .order_by(Account.id)
            .with_for_update()
        )
        # Apply credits first (allowing funds to pass through an account in one operation), then conditional
        # debits. The UPDATE fails when funds are insufficient, preventing races between concurrent requests.
        for acc_id in sorted(credits):
            await session.execute(
                update(Account)
                .where(Account.id == acc_id)
                .values(balance=Account.balance + credits[acc_id])
                .execution_options(synchronize_session=False)
            )
        for acc_id in sorted(debits):
            amount = debits[acc_id]
            res = await session.execute(
                update(Account)
                .where(
                    Account.id == acc_id,
                    or_(Account.allow_negative.is_(True), Account.balance >= amount),
                )
                .values(balance=Account.balance - amount)
                .execution_options(synchronize_session=False)
            )
            if res.rowcount != 1:  # ty: ignore[missing-attribute]
                raise InsufficientFunds(tr("Insufficient funds."))
        return PostResult(op.id, True)

    @staticmethod
    async def history(
        session: AsyncSession, account_id: int, limit: int = 10
    ) -> list[HistoryRow]:
        stmt = (
            select(LedgerEntry)
            .where(
                or_(
                    LedgerEntry.from_account_id == account_id,
                    LedgerEntry.to_account_id == account_id,
                )
            )
            .order_by(LedgerEntry.id.desc())
            .limit(limit)
        )
        out: list[HistoryRow] = []
        for e in (await session.execute(stmt)).scalars():
            sign = 1 if e.to_account_id == account_id else -1
            out.append(
                HistoryRow(
                    e.id, LedgerEntryKind(e.kind), sign * e.amount, e.memo, e.created_at
                )
            )
        return out

    @staticmethod
    async def supply(session: AsyncSession, currency_id: int) -> int:
        return (
            await session.execute(
                select(bigsum(Account.balance)).where(
                    Account.currency_id == currency_id
                )
            )
        ).scalar_one()

    @staticmethod
    async def sum_entries(
        session: AsyncSession,
        currency_id: int,
        kinds: Sequence[LedgerEntryKind | str],
        start: datetime,
        end: datetime,
        *,
        to_account: int | None = None,
        from_account: int | None = None,
    ) -> int:
        values = [LedgerEntryKind(kind).value for kind in kinds]
        stmt = select(bigsum(LedgerEntry.amount)).where(
            LedgerEntry.currency_id == currency_id,
            LedgerEntry.kind.in_(values),
            LedgerEntry.created_at >= start,
            LedgerEntry.created_at < end,
        )
        if to_account is not None:
            stmt = stmt.where(LedgerEntry.to_account_id == to_account)
        if from_account is not None:
            stmt = stmt.where(LedgerEntry.from_account_id == from_account)
        return (await session.execute(stmt)).scalar_one()

    @staticmethod
    async def reconcile(session: AsyncSession, currency_id: int) -> list[str]:
        """Compare balances with the ledger history. Return discrepancies; an empty list means they match."""
        problems: list[str] = []

        async def totals(column: Any) -> dict[int, int]:
            rows = await session.execute(
                select(column, bigsum(LedgerEntry.amount))
                .where(LedgerEntry.currency_id == currency_id, column.is_not(None))
                .group_by(column)
            )
            return {r[0]: int(r[1]) for r in rows}

        credit = await totals(LedgerEntry.to_account_id)
        debit = await totals(LedgerEntry.from_account_id)
        rows = (
            await session.execute(
                select(Account.id, Account.balance).where(
                    Account.currency_id == currency_id
                )
            )
        ).all()
        for acc_id, balance in rows:
            expected = credit.get(acc_id, 0) - debit.get(acc_id, 0)
            if expected != balance:
                problems.append(
                    tr(
                        "Account {id}: balance {balance} ≠ ledger history {expected}",
                        id=acc_id,
                        balance=balance,
                        expected=expected,
                    )
                )

        async def kind_total(kind: LedgerEntryKind) -> int:
            return (
                await session.execute(
                    select(bigsum(LedgerEntry.amount)).where(
                        LedgerEntry.currency_id == currency_id,
                        LedgerEntry.kind == kind.value,
                    )
                )
            ).scalar_one()

        minted, burned = (
            await kind_total(LedgerEntryKind.MINT),
            await kind_total(LedgerEntryKind.BURN),
        )
        supply = await Ledger.supply(session, currency_id)
        if supply != minted - burned:
            problems.append(
                tr(
                    "Money supply {supply} ≠ issued {minted} − burned {burned}",
                    supply=supply,
                    minted=minted,
                    burned=burned,
                )
            )
        return problems

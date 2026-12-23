"""
PikiBot Noncommercial License 1.1.0

(c) Copyright 2026-present, DA-344
"""

from __future__ import annotations

from decimal import Decimal

import rcrd
from rcrd.commands import Choice

from PikiBot.API import Context, group

from ..core.errors import InvalidInput
from ..core.rules_store import set_rule
from ..domain import catalog, government, inventory, market, stats, trade
from .base import EcoBundle, reply

_STATE_TEXT = {
    "done": "✅ Operation completed.",
    "failed": "❌ Operation cancelled (everything was rolled back): ",
}


class MarketBundle(EcoBundle, name="Market"):
    """Domestic market and cross-server trade."""

    @group("market", "Domestic market", fallback="offers")
    async def market(self, ctx: Context, good: str | None = None) -> None:
        """List open offers, optionally filtered by good."""
        async with self.eco.session(ctx) as s:
            info = await self.eco.country(s, ctx)
            rows = await market.list_offers(s, info.id, good)
            lines = [
                f"`#{o.id}` {o.quantity}× {o.good_name} at {info.fmt(o.unit_price)} ({o.seller_kind} {o.seller_id}){' 🌍' if o.international else ''}"
                for o in rows
            ]
        await reply(ctx, "\n".join(lines) or "There are no offers.")

    @market.autocomplete("good")
    async def market_good_autocomplete(
        self, interaction: rcrd.Interaction, current: str
    ) -> list[Choice]:
        return await self.catalog_choices(interaction, current, "goods")

    @market.duet(name="goods", description="Goods catalogue")
    async def goods(self, ctx: Context) -> None:
        async with self.eco.session(ctx) as s:
            goods = await catalog.get_goods(s)
        by_sector: dict[str, list[catalog.GoodData]] = {}
        for good in goods.values():
            by_sector.setdefault(good.sector, []).append(good)
        sections = [
            "## 🛒 Goods Catalog",
            "Buy supplies with `market buy OFFER_ID QUANTITY COMPANY_ID`.",
        ]
        for sector, items in sorted(by_sector.items()):
            sections.append(f"### {sector.title()}")
            sections.extend(
                f"• **{good.name}** · `{good.key}` · {good.category} · reference price {good.ref_price}"
                for good in sorted(items, key=lambda item: item.name.casefold())
            )
        sections.append(
            "\nList goods for sale with `market sell GOOD QUANTITY UNIT_PRICE COMPANY_ID`."
        )
        await reply(ctx, "\n".join(sections))

    @market.duet(
        name="prices",
        description="Observed prices (weighted average from the latest cycle with sales)",
    )
    async def prices(self, ctx: Context) -> None:
        async with self.eco.session(ctx) as s:
            info = await self.eco.country(s, ctx)
            table = await stats.price_table(s, info, info.cycle_now())
        await reply(ctx, "\n".join(f"`{k}` {info.fmt(v)}" for k, v in table.items()))

    @market.duet(name="stock", description="View your personal inventory")
    async def stock(self, ctx: Context) -> None:
        async with self.eco.session(ctx) as s:
            info = await self.eco.country(s, ctx)
            cid, _ = await self.actor(s, info, ctx)
            rows = await inventory.listing(s, "citizen", cid)
        await reply(
            ctx, ", ".join(f"{q}× {n}" for _, n, q in rows) or "Inventory is empty."
        )

    @market.duet(
        name="sell",
        description="List an offer (company_id=0: personal; export=True: available to other countries)",
    )
    async def sell(
        self,
        ctx: Context,
        good: str,
        quantity: int,
        unit_price: str,
        company_id: int = 0,
        export: bool = False,
    ) -> None:
        async with self.eco.session(ctx) as s:
            info = await self.eco.country(s, ctx)
            kind, oid, acc, label = await self.acting_party(s, info, ctx, company_id)
            offer = await market.create_offer(
                s,
                info,
                await self.eco.rules(s, info),
                seller_kind=kind,
                seller_id=oid,
                seller_account=acc,
                good_key=good,
                quantity=quantity,
                unit_price=info.parse(unit_price),
                international=export,
                key=self.eco.key(ctx, "of"),
            )
        await reply(
            ctx,
            f"🏷️ Offer `#{offer}` listed ({label}){' and made available to other countries' if export else ''}. The stock is held in escrow.",
        )

    @sell.autocomplete("good")
    async def sell_good_autocomplete(
        self, interaction: rcrd.Interaction, current: str
    ) -> list[Choice]:
        return await self.catalog_choices(interaction, current, "goods")

    @market.duet(
        name="buy", description="Buy a domestic offer (company_id=0: as an individual)"
    )
    async def buy(
        self, ctx: Context, offer_id: int, quantity: int, company_id: int = 0
    ) -> None:
        async with self.eco.session(ctx) as s:
            info = await self.eco.country(s, ctx)
            kind, oid, _, _ = await self.acting_party(s, info, ctx, company_id)
            r = await market.buy(
                s,
                info,
                offer_id=offer_id,
                quantity=quantity,
                buyer_kind=kind,
                buyer_id=oid,
                key=self.eco.key(ctx, "buy"),
                actor_id=ctx.author.id,
            )
            msg = f"🛒 Bought {r.quantity}× {r.good_name} for {info.fmt(r.amount)}.\n{r.explanation}"
        await reply(ctx, msg)

    @market.duet(
        name="cancel", description="Cancel one of your offers and recover the stock"
    )
    async def cancel(self, ctx: Context, offer_id: int, company_id: int = 0) -> None:
        async with self.eco.session(ctx) as s:
            info = await self.eco.country(s, ctx)
            kind, oid, _, _ = await self.acting_party(s, info, ctx, company_id)
            back = await market.cancel_offer(s, offer_id, kind, oid)
        await reply(
            ctx, f"✅ Offer cancelled; {back} units returned to your inventory."
        )

    # ---- trade interdomestic
    @group("trade", "Cross-server trade", fallback="offers")
    async def trade(self, ctx: Context) -> None:
        """List exportable offers from other countries, with prices converted to your reference currency."""
        async with self.eco.session(ctx) as s:
            info = await self.eco.country(s, ctx)
            rows = await trade.list_foreign_offers(s, info)
            lines = [
                f"`#{i}` {q}× {n} at ≈{info.fmt(p)} — {origin}"
                for i, _, n, q, p, origin in rows
            ]
        await reply(ctx, "\n".join(lines) or "There are no cross-server offers.")

    @trade.duet(
        name="buy",
        description="Import goods from another country (cross-server offer ID)",
    )
    async def trade_buy(
        self, ctx: Context, offer_id: int, quantity: int, company_id: int = 0
    ) -> None:
        async with self.eco.session(ctx) as s:
            info = await self.eco.country(s, ctx)
            rules = await self.eco.rules(s, info)
            kind, oid, _, _ = await self.acting_party(s, info, ctx, company_id)
            r = await trade.buy_foreign(
                s,
                self.eco.settings,
                info,
                rules,
                offer_id=offer_id,
                quantity=quantity,
                buyer_kind=kind,
                buyer_id=oid,
                key=self.eco.key(ctx, "imp"),
                actor_id=ctx.author.id,
            )
            msg = f"🚢 Imported {r.quantity}× {r.good_name}; paid {info.fmt(r.amount)} plus duties and logistics.\n{r.explanation}"
        await reply(ctx, msg)

    async def _company_id_autocomplete(
        self, interaction: rcrd.Interaction, current: int
    ) -> list[Choice]:
        return await self.company_choices(interaction, current, include_personal=True)

    for _command in (sell, buy, cancel, trade_buy):
        _command.autocomplete("company_id")(_company_id_autocomplete)
    del _command

    @trade.group("rate", "Reference value of your currency")
    async def rate_group(self, ctx: Context) -> None:
        await reply(
            ctx,
            "Use `trade rate show` to view reference rates or `trade rate set` to update yours.",
        )

    @rate_group.duet(
        name="show",
        description="Reference value of your currency against other countries",
    )
    async def rate(self, ctx: Context) -> None:
        from sqlalchemy import select

        from ..core.models import Country
        from ..domain.countries import load_country

        async with self.eco.session(ctx) as s:
            info = await self.eco.country(s, ctx)
            ids = list(
                (
                    await s.execute(
                        select(Country.id)
                        .where(Country.id != info.id)
                        .order_by(Country.name)
                    )
                ).scalars()
            )
            lines = []
            for cid in ids:
                other = await load_country(s, country_id=cid)
                lines.append(
                    f"1 {info.code} = {await trade.rate_between(s, info, other):.6f} {other.code} ({other.name}, id {other.guild_id})"
                )
        await reply(ctx, "\n".join(lines) or "There are no other currencies.")

    @rate_group.duet(
        name="set", description="Set the reference value of your currency (government)"
    )
    async def set_rate(self, ctx: Context, value: str) -> None:
        try:
            new = Decimal(value)
        except Exception:
            raise InvalidInput("Invalid value.") from None
        async with self.eco.session(ctx) as s:
            info = await self.eco.country(s, ctx)
            government.assert_government(info, ctx.author.id)
            await trade.set_reference_rate(s, self.eco.settings, info, new)
        await reply(ctx, f"✅ Reference value for {info.code}: {new}")

    @trade.duet(
        name="deposit",
        description="Add Treasury liquidity to the clearing house (government)",
    )
    async def deposit(self, ctx: Context, amount: str) -> None:
        async with self.eco.session(ctx) as s:
            info = await self.eco.country(s, ctx)
            government.assert_government(info, ctx.author.id)
            value = info.parse(amount)
            await trade.deposit_clearing(
                s, info, value, ctx.author.id, self.eco.key(ctx, "clr")
            )
        await reply(
            ctx,
            f"✅ Added {info.fmt(value)} to the clearing house (required to pay for exports).",
        )

    @trade.duet(
        name="embargo",
        description="Embargo another country by server ID; use `0` to clear the list",
    )
    async def embargo(self, ctx: Context, guild_id: int) -> None:
        from ..core.rules import parse_rule

        async with self.eco.session(ctx) as s:
            info = await self.eco.country(s, ctx)
            government.assert_government(info, ctx.author.id)
            rules = await self.eco.rules(s, info)
            current = set(rules["trade.embargo"])
            current = set() if guild_id == 0 else current ^ {guild_id}
            await set_rule(
                s,
                info.id,
                "trade.embargo",
                parse_rule(
                    rules.spec("trade.embargo"),
                    ",".join(map(str, current)),
                    info.decimals,
                ),
                author_id=ctx.author.id,
                cycle=info.cycle_now(),
            )
        await reply(ctx, f"📜 Current embargoes: {sorted(current) or 'none'}")

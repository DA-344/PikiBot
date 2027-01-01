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
from ..core.i18n import N_, tr
from ..core.rules_store import set_rule
from ..domain import catalog, government, inventory, market, stats, trade
from .base import EcoBundle, matching_id_choices, private, quiet, reply, taxes
from .panels import open_page

MARKET = ("market", N_("Open market"))


class MarketBundle(EcoBundle, name="Market"):
    """Domestic market and cross-server trade."""

    @group("market", "Buy and sell in the country", fallback="offers")
    @private
    async def market(self, ctx: Context, good: str | None = None) -> None:
        """See what is for sale, and buy or sell with buttons.

        Parameters
        ----------
        good:
            Only show this good
        """
        await open_page(self.eco, ctx, f"market.{good}" if good else "market")

    @market.autocomplete("good")
    async def market_good_autocomplete(
        self, interaction: rcrd.Interaction, current: str
    ) -> list[Choice]:
        return await self.catalog_choices(interaction, current, "goods")

    @market.duet(name="goods", description="Goods catalogue")
    async def goods(self, ctx: Context) -> None:
        async with self.eco.session(ctx) as s:
            goods = await catalog.get_goods(s)
            sectors = await catalog.get_sectors(s)
        by_sector: dict[str, list[catalog.GoodData]] = {}
        for good in goods.values():
            by_sector.setdefault(good.sector, []).append(good)
        sections = []
        for sector, items in sorted(by_sector.items()):
            sections.append(f"### {sectors[sector].name}")
            sections.extend(
                tr(
                    "**{name}** · usual price {price:g}",
                    name=good.name,
                    price=float(good.ref_price),
                )
                for good in sorted(items, key=lambda item: item.name.casefold())
            )
        await reply(ctx, "\n".join(sections), title=tr("🛒 Goods"), page=MARKET)

    @market.duet(
        name="prices",
        description="Observed prices (weighted average from the latest cycle with sales)",
    )
    async def prices(self, ctx: Context) -> None:
        async with self.eco.session(ctx) as s:
            info = await self.eco.country(s, ctx)
            table = await stats.price_table(s, info, info.cycle_now())
            goods = await catalog.get_goods(s)
        await reply(
            ctx,
            "\n".join(f"**{goods[k].name}** · {info.fmt(v)}" for k, v in table.items()),
            title=tr("🏷️ Prices"),
            page=MARKET,
        )

    @market.duet(name="stock", description="View your personal inventory")
    async def stock(self, ctx: Context) -> None:
        async with self.eco.session(ctx) as s:
            info = await self.eco.country(s, ctx)
            cid, _ = await self.actor(s, info, ctx)
            rows = await inventory.listing(s, "citizen", cid)
        await reply(
            ctx,
            "\n".join(f"{q:,} × {n}" for _, n, q in rows) or tr("You have no goods."),
            title=tr("📦 Your goods"),
            page=MARKET,
        )

    @market.duet(
        name="sell",
        description="List an offer from your goods or a company",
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
        """
        Parameters
        ----------
        good:
            What to sell
        quantity:
            How many units
        unit_price:
            The price of each unit
        company_id:
            Your company, or empty for yourself
        export:
            Also sell it to other countries
        """
        async with self.eco.session(ctx) as s:
            info = await self.eco.country(s, ctx)
            kind, oid, acc, label = await self.acting_party(s, info, ctx, company_id)
            await market.create_offer(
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
            tr(
                "🏷️ {quantity:,} units are for sale by {seller}{export}. They are set aside until they sell.",
                quantity=quantity,
                seller=label,
                export=tr(", also in other countries") if export else "",
            ),
            page=MARKET,
        )

    @sell.autocomplete("good")
    async def sell_good_autocomplete(
        self, interaction: rcrd.Interaction, current: str
    ) -> list[Choice]:
        return await self.catalog_choices(interaction, current, "goods")

    @market.duet(name="buy", description="Buy an offer, for you or for a company")
    async def buy(
        self, ctx: Context, offer_id: int, quantity: int, company_id: int = 0
    ) -> None:
        """
        Parameters
        ----------
        offer_id:
            The offer or its ID
        quantity:
            How many units
        company_id:
            Your company, or empty for yourself
        """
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
            msg = tr(
                "🛒 Bought {quantity}× {good} for {amount}.{taxes}",
                quantity=r.quantity,
                good=r.good_name,
                amount=info.fmt(r.amount),
                taxes=taxes(r.explanation),
            )
        await reply(ctx, msg, page=MARKET)

    @market.duet(
        name="cancel", description="Cancel one of your offers and recover the stock"
    )
    async def cancel(self, ctx: Context, offer_id: int, company_id: int = 0) -> None:
        """
        Parameters
        ----------
        offer_id:
            The offer or its ID
        company_id:
            The company that made it, if any
        """
        async with self.eco.session(ctx) as s:
            info = await self.eco.country(s, ctx)
            kind, oid, _, _ = await self.acting_party(s, info, ctx, company_id)
            back = await market.cancel_offer(s, offer_id, kind, oid)
        await reply(
            ctx,
            tr("✅ Offer cancelled. You got {quantity:,} units back.", quantity=back),
            page=MARKET,
        )

    # ---- trade with other countries
    @group("trade", "Trade with other countries", fallback="offers")
    @private
    async def trade(self, ctx: Context) -> None:
        """See goods from other countries, with prices in your currency."""
        await open_page(self.eco, ctx, "imports")

    @trade.duet(
        name="buy",
        description="Import goods from another country (cross-server offer ID)",
    )
    async def trade_buy(
        self, ctx: Context, offer_id: int, quantity: int, company_id: int = 0
    ) -> None:
        """
        Parameters
        ----------
        offer_id:
            The offer or its ID
        quantity:
            How many units
        company_id:
            Your company, or empty for yourself
        """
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
            msg = tr(
                "🚢 Imported {quantity}× {good}; paid {amount} plus duties and logistics.{taxes}",
                quantity=r.quantity,
                good=r.good_name,
                amount=info.fmt(r.amount),
                taxes=taxes(r.explanation),
            )
        await reply(ctx, msg)

    async def _company_id_autocomplete(
        self, interaction: rcrd.Interaction, current: int
    ) -> list[Choice]:
        return await self.company_choices(interaction, current, include_personal=True)

    for _command in (sell, buy, cancel, trade_buy):
        _command.autocomplete("company_id")(_company_id_autocomplete)
    del _command

    @quiet
    async def _offer_autocomplete(
        self, interaction: rcrd.Interaction, current: str
    ) -> list[Choice]:
        async with self.eco.session(interaction) as s:
            info = await self.eco.country(s, interaction)
            offers = await market.list_offers(s, info.id, limit=100)
        return matching_id_choices(
            current,
            (
                (
                    tr(
                        "{good} · {quantity:,} at {price} (#{id})",
                        good=offer.good_name,
                        quantity=offer.quantity,
                        price=info.fmt(offer.unit_price),
                        id=offer.id,
                    ),
                    offer.id,
                )
                for offer in offers
            ),
        )

    buy.autocomplete("offer_id")(_offer_autocomplete)
    cancel.autocomplete("offer_id")(_offer_autocomplete)

    @trade_buy.autocomplete("offer_id")
    @quiet
    async def foreign_offer_autocomplete(
        self, interaction: rcrd.Interaction, current: str
    ) -> list[Choice]:
        async with self.eco.session(interaction) as s:
            info = await self.eco.country(s, interaction)
            rows = await trade.list_foreign_offers(s, info, 25)
        return matching_id_choices(
            current,
            (
                (f"{name} · {quantity:,} at ≈{info.fmt(price)} · {origin}", offer_id)
                for offer_id, _, name, quantity, price, origin in rows
            ),
        )

    @group("rate", "Reference value of the currency", fallback="show")
    async def rate(self, ctx: Context) -> None:
        """What your currency is worth in the other countries."""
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
        await reply(ctx, "\n".join(lines) or tr("There are no other currencies."))

    @rate.duet(
        name="set", description="Set the reference value of the currency (leader)"
    )
    async def set_rate(self, ctx: Context, value: str) -> None:
        """
        Parameters
        ----------
        value:
            The new value, more than 0
        """
        try:
            new = Decimal(value)
        except Exception:
            raise InvalidInput(tr("Invalid value.")) from None
        async with self.eco.session(ctx) as s:
            info = await self.eco.country(s, ctx)
            government.assert_government(info, ctx.author.id)
            await trade.set_reference_rate(s, self.eco.settings, info, new)
        await reply(
            ctx, tr("✅ Reference value for {code}: {value}", code=info.code, value=new)
        )

    @trade.duet(
        name="deposit",
        description="Add money from the treasury to pay for exports (leader)",
    )
    async def deposit(self, ctx: Context, amount: str) -> None:
        """
        Parameters
        ----------
        amount:
            How much to add
        """
        async with self.eco.session(ctx) as s:
            info = await self.eco.country(s, ctx)
            government.assert_government(info, ctx.author.id)
            value = info.parse(amount)
            await trade.deposit_clearing(
                s, info, value, ctx.author.id, self.eco.key(ctx, "clr")
            )
        await reply(
            ctx,
            tr(
                "✅ Added {amount} to the clearing house (required to pay for exports).",
                amount=info.fmt(value),
            ),
        )

    @trade.duet(
        name="embargo",
        description="Embargo another country by server ID, or 0 to end them all (leader)",
    )
    async def embargo(self, ctx: Context, guild_id: int) -> None:
        """
        Parameters
        ----------
        guild_id:
            Its server ID (again to end it), or 0 to end all
        """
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
        await reply(
            ctx,
            tr(
                "📜 Current embargoes: {countries}",
                countries=sorted(current) or tr("none"),
            ),
        )

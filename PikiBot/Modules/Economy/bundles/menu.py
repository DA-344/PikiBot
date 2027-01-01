"""
PikiBot Noncommercial License 1.1.0

(c) Copyright 2026-present, DA-344
"""

# The buttons, select menus and forms of the pages in ``panels.py``. Everybody can use the buttons of a
# message: an action is always done as the user who clicked, and only the owner's message is changed.
from __future__ import annotations

from collections.abc import Awaitable, Callable
from typing import TYPE_CHECKING, Any

import rcrd

from ..core.enums import (
    AccountKind,
    CompanyType,
    LedgerEntryKind,
    OfferStatus,
    RuleKind,
)
from ..core.errors import InvalidInput, NotFound
from ..core.i18n import N_, tr
from ..core.ledger import Ledger, Leg
from ..core.models import Good, Offer
from ..core.money import from_minor
from ..core.rules import describe, parse_rule
from ..core.rules_store import set_rule
from ..domain import (
    bank,
    catalog,
    companies,
    countries,
    government,
    inventory,
    market,
    politics,
    production,
    stats,
    trade,
)
from .base import COMPONENTS_V2, NO_PINGS, EcoBundle, deferred, respond_error, taxes
from .guide import open_guide
from .panels import render
from .sector_guide import open_sectors

if TYPE_CHECKING:
    from sqlalchemy.ext.asyncio import AsyncSession

    from PikiBot.API import Bot

    from ..core.runtime import Economy
    from ..domain.companies import CompanyInfo
    from ..domain.countries import CountryInfo
    from .business import BusinessBundle

__all__ = ("MenuBundle",)

MONEY_FORMS = {
    "deposit": (N_("Add money"), N_("It leaves your balance")),
    "withdraw": (N_("Withdraw money"), N_("It leaves the company")),
    "dividend": (N_("Pay dividends"), N_("Shared according to the shares")),
    "fund": (N_("Fund from the treasury"), N_("It leaves the treasury")),
}


def _whole(text: str, name: str) -> int:
    try:
        return int(text.strip().replace(",", ""))
    except ValueError:
        raise InvalidInput(tr("{name} must be a whole number.", name=name)) from None


def _items(values: dict[str, int], goods: dict[str, catalog.GoodData]) -> str:
    return " + ".join(
        f"{quantity} {goods[key].name}" for key, quantity in values.items()
    )


class MenuBundle(EcoBundle, name="Economy menu"):
    """The economy menu."""

    def __init__(self, bot: Bot, economy: Economy, business: BusinessBundle) -> None:
        super().__init__(bot, economy)
        self.business = business

    # -- navigation

    async def show(
        self,
        interaction: rcrd.Interaction,
        owner: int,
        page: str,
        notice: str | None = None,
    ) -> None:
        """Show a page in the message that was used, or in a new one if it belongs to someone else.

        The interaction must be deferred.
        """
        assert interaction.author is not None
        components = await render(self.eco, interaction, page, notice)
        if interaction.message is not None and interaction.author.id == owner:
            await interaction.edit_original_response(
                components=components, flags=COMPONENTS_V2, allowed_mentions=NO_PINGS
            )
        else:
            await interaction.followup(
                components=components,
                flags=COMPONENTS_V2,
                allowed_mentions=NO_PINGS,
                ephemeral=True,
            )

    @rcrd.component_listener("eco:go:{owner}:{slot}:{page}")
    @deferred()
    async def go(self, interaction: rcrd.Interaction, owner: int, page: str) -> None:
        await self.show(interaction, owner, page)

    @rcrd.component_listener("eco:open:{owner}:{slot}:{page}")
    @deferred(thinking=True)
    async def open(self, interaction: rcrd.Interaction, page: str) -> None:
        if page == "guide":
            await open_guide(self.eco, interaction)
        elif page == "sectors":
            await open_sectors(self.eco, interaction)
        else:
            # The message is a result that other users may want to see, so it is kept.
            await self.show(interaction, 0, page)

    @deferred()
    async def show_picked(
        self, interaction: rcrd.Interaction, owner: int, page: str
    ) -> None:
        await self.show(interaction, owner, page)

    @rcrd.component_listener("eco:pick:{owner}:{kind}")
    async def pick(self, interaction: rcrd.Interaction, owner: int, kind: str) -> None:
        value = interaction.values[0]
        if kind == "market":
            page = "market" if value == "all" else f"market.{value}"
            await self.show_picked(interaction, owner, page)
        elif kind == "candidate":
            await self.show_picked(interaction, owner, f"ballot.for.{value}")
        elif kind == "rule":
            await self.rule_form(interaction, owner, value)

    @rcrd.component_listener("eco:do:{owner}:{slot}:{action}")
    async def do(self, interaction: rcrd.Interaction, owner: int, action: str) -> None:
        name, *arguments = action.split(".")
        # Some actions are done right away, and the others open a form, which cannot be deferred.
        actions: dict[str, Callable[..., Awaitable[None]]] = {
            "join": self.join,
            "work": self.work,
            "take": self.take,
            "quit": self.quit,
            "cancel": self.cancel,
            "candidate": self.candidate,
            "vote": self.vote,
            "loan": self.loan,
            "found": self.found_form,
            "appoint": self.appoint_form,
            "pay": self.pay_form,
            "buy": self.buy_form,
            "import": self.import_form,
            "sell": self.sell_form,
            "create": self.create_form,
            "produce": self.produce_form,
            "hire": self.hire_form,
        }
        if name in actions:
            await actions[name](interaction, owner, *arguments)
        elif name in MONEY_FORMS:
            await self.money_form(interaction, owner, name, *arguments)

    # -- actions

    @deferred()
    async def join(self, interaction: rcrd.Interaction, owner: int) -> None:
        assert interaction.author is not None
        async with self.eco.session(interaction) as s:
            info = await self.eco.country(s, interaction)
            await countries.register_citizen(
                s, info, await self.eco.rules(s, info), interaction.author.id
            )
        await self.show(
            interaction,
            owner,
            "home",
            tr("👋 Welcome to {country}!", country=info.name),
        )

    @deferred()
    async def work(self, interaction: rcrd.Interaction, owner: int) -> None:
        lines = await self.business.record_shift(interaction)
        await self.show(interaction, owner, "jobs", "\n".join(lines))

    @deferred()
    async def take(self, interaction: rcrd.Interaction, owner: int, job: str) -> None:
        async with self.eco.session(interaction) as s:
            info = await self.eco.country(s, interaction)
            citizen_id, _ = await self.actor(s, info, interaction)
            title = await companies.take_job(
                s, info, await self.eco.rules(s, info), citizen_id, int(job)
            )
        await self.show(
            interaction,
            owner,
            "jobs",
            tr("🤝 You got the job: **{title}**. Start now!", title=title),
        )

    @deferred()
    async def quit(self, interaction: rcrd.Interaction, owner: int, job: str) -> None:
        async with self.eco.session(interaction) as s:
            info = await self.eco.country(s, interaction)
            citizen_id, _ = await self.actor(s, info, interaction)
            await companies.quit_job(s, citizen_id, int(job))
        await self.show(interaction, owner, "jobs", tr("✅ You left the job."))

    @deferred()
    async def cancel(
        self, interaction: rcrd.Interaction, owner: int, offer: str
    ) -> None:
        async with self.eco.session(interaction) as s:
            info = await self.eco.country(s, interaction)
            row = await s.get(Offer, int(offer))
            if row is None or row.country_id != info.id:
                raise NotFound(tr("That offer does not exist anymore."))
            kind, seller, _, _ = await self.acting_party(
                s, info, interaction, row.seller_company_id or 0
            )
            back = await market.cancel_offer(s, int(offer), kind, seller)
        await self.show(
            interaction,
            owner,
            "market",
            tr("✅ You got {quantity:,} units back.", quantity=back),
        )

    @deferred()
    async def candidate(self, interaction: rcrd.Interaction, owner: int) -> None:
        async with self.eco.session(interaction) as s:
            info = await self.eco.country(s, interaction)
            citizen_id, _ = await self.actor(s, info, interaction)
            await politics.register_candidate(s, info.id, citizen_id)
        await self.show(interaction, owner, "votes", tr("🙋 You are now a candidate."))

    @deferred()
    async def vote(
        self, interaction: rcrd.Interaction, owner: int, choice: str, target: str
    ) -> None:
        async with self.eco.session(interaction) as s:
            info = await self.eco.country(s, interaction)
            citizen_id, _ = await self.actor(s, info, interaction)
            if choice == "for":
                await politics.vote_candidate(s, info.id, citizen_id, int(target))
            else:
                await politics.vote_proposal(
                    s, info.id, int(target), citizen_id, choice == "yes"
                )
        await self.show(interaction, owner, "votes", tr("🗳️ Your vote was counted."))

    @deferred()
    async def loan(
        self, interaction: rcrd.Interaction, owner: int, amount: str, installments: str
    ) -> None:
        assert interaction.author is not None
        async with self.eco.session(interaction) as s:
            info = await self.eco.country(s, interaction)
            government.assert_government(info, interaction.author.id)
            message = interaction.message
            await bank.request_loan(
                s,
                self.eco.settings,
                info,
                int(amount),
                int(installments),
                info.cycle_now(),
                interaction.author.id,
                # The same quote can only be accepted once, even if the button is used twice.
                f"loan:{message.id}" if message else self.eco.key(interaction, "loan"),
            )
        await self.show(
            interaction,
            owner,
            "country",
            tr(
                "✅ The treasury received a loan of {amount}.",
                amount=info.fmt(int(amount)),
            ),
        )

    # -- forms

    @staticmethod
    async def _send_form(
        interaction: rcrd.Interaction,
        owner: int,
        name: str,
        title: str,
        fields: list[rcrd.ModalComponentLike],
    ) -> None:
        await interaction.send_modal(f"eco:form:{owner}:{name}", title[:45], fields)

    async def _companies(
        self, s: AsyncSession, info: CountryInfo, interaction: rcrd.Interaction
    ) -> tuple[int, list[CompanyInfo]]:
        assert interaction.author is not None
        citizen_id, _ = await self.actor(s, info, interaction)
        return citizen_id, await companies.managed_companies(
            s, info, citizen_id, interaction.author.id
        )

    async def found_form(self, interaction: rcrd.Interaction, owner: int) -> None:
        await self.eco.require_admin(interaction)
        await self._send_form(
            interaction,
            owner,
            "found",
            tr("Set up the economy"),
            [
                rcrd.Label(
                    tr("Country name"),
                    rcrd.TextInput("name", min_length=3, max_length=32),
                ),
                rcrd.Label(
                    tr("Currency code"),
                    rcrd.TextInput(
                        "code", min_length=2, max_length=5, placeholder="PKB"
                    ),
                    description=tr("2 to 5 letters"),
                ),
                rcrd.Label(
                    tr("Currency symbol"),
                    rcrd.TextInput("symbol", max_length=4, value="$"),
                ),
                rcrd.Label(
                    tr("How long is a day?"),
                    rcrd.RadioGroup(
                        "hours",
                        [
                            rcrd.ChoiceOption(tr("24 hours"), "24", default=True),
                            rcrd.ChoiceOption(tr("12 hours"), "12"),
                            rcrd.ChoiceOption(tr("6 hours"), "6"),
                            rcrd.ChoiceOption(tr("1 hour"), "1"),
                        ],
                    ),
                    description=tr(
                        "Wages and taxes are paid once a day. This cannot be changed later."
                    ),
                ),
            ],
        )

    @rcrd.modal_listener("eco:form:{owner}:found")
    @deferred()
    async def on_found(
        self,
        interaction: rcrd.Interaction,
        owner: int,
        name: str,
        code: str,
        symbol: str,
        hours: int,
    ) -> None:
        assert interaction.author is not None and interaction.guild_id is not None
        await self.eco.require_admin(interaction)
        async with self.eco.session(interaction) as s:
            code = code.strip().upper()
            info = await countries.found_country(
                s,
                self.eco.settings,
                guild_id=interaction.guild_id,
                name=name.strip(),
                code=code,
                symbol=symbol.strip(),
                decimals=2,
                currency_name=code,
                cycle_hours=hours,
            )
            await countries.register_citizen(
                s, info, await self.eco.rules(s, info), interaction.author.id
            )
        await self.show(
            interaction,
            owner,
            "home",
            tr(
                "🎉 **{country}** is ready, and you are its first citizen. Everybody can join with `eco menu`.",
                country=info.name,
            ),
        )

    async def appoint_form(self, interaction: rcrd.Interaction, owner: int) -> None:
        await self.eco.require_admin(interaction)
        await self._send_form(
            interaction,
            owner,
            "appoint",
            tr("Choose a leader"),
            [
                rcrd.Label(
                    tr("Leader"),
                    rcrd.UserSelect("member"),
                    description=tr(
                        "They must have joined the economy. You can choose yourself."
                    ),
                )
            ],
        )

    @rcrd.modal_listener("eco:form:{owner}:appoint")
    @deferred()
    async def on_appoint(
        self, interaction: rcrd.Interaction, owner: int, member: rcrd.Member
    ) -> None:
        await self.eco.require_admin(interaction)
        async with self.eco.session(interaction) as s:
            info = await self.eco.country(s, interaction)
            await self.other_citizen(s, info, member)
            await government.set_representative(s, info, member.id)
        await self.show(
            interaction,
            owner,
            "home",
            tr("👑 {member} is now the leader.", member=member.mention),
        )

    async def pay_form(self, interaction: rcrd.Interaction, owner: int) -> None:
        async with self.eco.session(interaction) as s:
            info = await self.eco.country(s, interaction)
            _, account = await self.actor(s, info, interaction)
            balance = await Ledger.balance(s, account)
        await self._send_form(
            interaction,
            owner,
            "pay",
            tr("Send money"),
            [
                rcrd.Label(tr("Who gets it?"), rcrd.UserSelect("member")),
                rcrd.Label(
                    tr("Amount"),
                    rcrd.TextInput("amount", max_length=20),
                    description=tr("You have {balance}", balance=info.fmt(balance)),
                ),
                rcrd.Label(
                    tr("Message"),
                    rcrd.TextInput("memo", max_length=100, required=False),
                ),
            ],
        )

    @rcrd.modal_listener("eco:form:{owner}:pay")
    @deferred()
    async def on_pay(
        self,
        interaction: rcrd.Interaction,
        owner: int,
        member: rcrd.Member,
        amount: str,
        memo: str = "",
    ) -> None:
        assert interaction.author is not None
        if member.id == interaction.author.id:
            raise InvalidInput(tr("You cannot send money to yourself."))
        async with self.eco.session(interaction) as s:
            info = await self.eco.country(s, interaction)
            _, source = await self.actor(s, info, interaction)
            _, target = await self.other_citizen(s, info, member)
            value = info.parse(amount)
            kind = LedgerEntryKind.TRANSFER
            await Ledger.post(
                s,
                kind,
                [Leg(value, kind, source, target, memo=memo or None)],
                key=self.eco.key(interaction, "pay"),
                actor_id=interaction.author.id,
            )
        await self.show(
            interaction,
            owner,
            "home",
            tr(
                "💸 You sent {amount} to {member}.",
                amount=info.fmt(value),
                member=member.mention,
            ),
        )

    def _buyer_field(self, managed: list[CompanyInfo]) -> list[rcrd.ModalComponentLike]:
        if not managed:
            return []
        return [
            rcrd.Label(
                tr("Who is buying?"),
                rcrd.StringSelect(
                    "buyer",
                    [
                        rcrd.SelectOption(
                            tr("Me"),
                            "0",
                            description=tr("Your own money"),
                            default=True,
                        ),
                        *(
                            rcrd.SelectOption(
                                company.name, str(company.id), description=tr("Company")
                            )
                            for company in managed
                        ),
                    ],
                ),
            )
        ]

    async def buy_form(
        self, interaction: rcrd.Interaction, owner: int, offer: str
    ) -> None:
        async with self.eco.session(interaction) as s:
            info = await self.eco.country(s, interaction)
            _, managed = await self._companies(s, info, interaction)
            row = await s.get(Offer, int(offer))
            if (
                row is None
                or row.country_id != info.id
                or row.status != OfferStatus.OPEN
            ):
                raise NotFound(tr("That offer does not exist anymore."))
            good = await s.get(Good, row.good_id)
            assert good is not None
            title = tr("Buy {good}", good=good.name)
            fields: list[rcrd.ModalComponentLike] = [
                rcrd.Label(
                    tr("How many?"),
                    rcrd.TextInput("quantity", max_length=12, value="1"),
                    description=tr(
                        "{quantity:,} left at {price} each, before taxes",
                        quantity=row.quantity,
                        price=info.fmt(row.unit_price),
                    ),
                ),
                *self._buyer_field(managed),
            ]
        await self._send_form(interaction, owner, f"buy.{offer}", title, fields)

    @rcrd.modal_listener("eco:form:{owner}:buy.{offer}")
    @deferred()
    async def on_buy(
        self,
        interaction: rcrd.Interaction,
        owner: int,
        offer: int,
        quantity: str,
        buyer: int = 0,
    ) -> None:
        assert interaction.author is not None
        async with self.eco.session(interaction) as s:
            info = await self.eco.country(s, interaction)
            kind, buyer_id, _, _ = await self.acting_party(s, info, interaction, buyer)
            receipt = await market.buy(
                s,
                info,
                offer_id=offer,
                quantity=_whole(quantity, tr("The quantity")),
                buyer_kind=kind,
                buyer_id=buyer_id,
                key=self.eco.key(interaction, "buy"),
                actor_id=interaction.author.id,
            )
        await self.show(
            interaction,
            owner,
            "market",
            tr(
                "🛒 You bought {quantity:,} × **{good}** for {amount}.{taxes}",
                quantity=receipt.quantity,
                good=receipt.good_name,
                amount=info.fmt(receipt.amount),
                taxes=taxes(receipt.explanation),
            ),
        )

    async def import_form(
        self, interaction: rcrd.Interaction, owner: int, offer: str
    ) -> None:
        async with self.eco.session(interaction) as s:
            info = await self.eco.country(s, interaction)
            _, managed = await self._companies(s, info, interaction)
        await self._send_form(
            interaction,
            owner,
            f"import.{offer}",
            tr("Import goods"),
            [
                rcrd.Label(
                    tr("How many?"),
                    rcrd.TextInput("quantity", max_length=12, value="1"),
                    description=tr("Transport and tariffs are added to the price"),
                ),
                *self._buyer_field(managed),
            ],
        )

    @rcrd.modal_listener("eco:form:{owner}:import.{offer}")
    @deferred()
    async def on_import(
        self,
        interaction: rcrd.Interaction,
        owner: int,
        offer: int,
        quantity: str,
        buyer: int = 0,
    ) -> None:
        assert interaction.author is not None
        async with self.eco.session(interaction) as s:
            info = await self.eco.country(s, interaction)
            kind, buyer_id, _, _ = await self.acting_party(s, info, interaction, buyer)
            receipt = await trade.buy_foreign(
                s,
                self.eco.settings,
                info,
                await self.eco.rules(s, info),
                offer_id=offer,
                quantity=_whole(quantity, tr("The quantity")),
                buyer_kind=kind,
                buyer_id=buyer_id,
                key=self.eco.key(interaction, "imp"),
                actor_id=interaction.author.id,
            )
        await self.show(
            interaction,
            owner,
            "imports",
            tr(
                "🚢 You imported {quantity:,} × **{good}** for {amount}, plus transport and tariffs.{taxes}",
                quantity=receipt.quantity,
                good=receipt.good_name,
                amount=info.fmt(receipt.amount),
                taxes=taxes(receipt.explanation),
            ),
        )

    async def sell_form(
        self, interaction: rcrd.Interaction, owner: int, company: str = "0"
    ) -> None:
        async with self.eco.session(interaction) as s:
            info = await self.eco.country(s, interaction)
            citizen_id, managed = await self._companies(s, info, interaction)
            holders = [
                (AccountKind.COMPANY, item.id, item.name)
                for item in managed
                if company == "0" or item.id == int(company)
            ]
            if company == "0":
                holders.insert(0, (AccountKind.CITIZEN, citizen_id, tr("You")))
            prices = await stats.price_table(s, info, info.cycle_now())
            options = [
                rcrd.SelectOption(
                    f"{name} · {holder}"[:100],
                    # 0 is the user, like in the commands.
                    f"{holder_id if kind is AccountKind.COMPANY else 0}:{key}",
                    description=tr(
                        "{quantity:,} in stock · usual price {price}",
                        quantity=quantity,
                        price=info.fmt(prices[key]),
                    ),
                )
                for kind, holder_id, holder in holders
                for key, name, quantity in await inventory.listing(s, kind, holder_id)
            ]
        if not options:
            raise InvalidInput(
                tr(
                    "You have nothing to sell. Produce goods with a company, or buy them first."
                )
            )
        await self._send_form(
            interaction,
            owner,
            "sell" if company == "0" else f"sell.{company}",
            tr("Sell goods"),
            [
                rcrd.Label(
                    tr("What do you sell?"), rcrd.StringSelect("item", options[:25])
                ),
                rcrd.Label(tr("How many?"), rcrd.TextInput("quantity", max_length=12)),
                rcrd.Label(
                    tr("Price of each one"),
                    rcrd.TextInput("price", max_length=20),
                    description=tr(
                        "The goods are set aside until they sell or you take them back"
                    ),
                ),
                rcrd.Label(
                    tr("Sell to other countries too"),
                    rcrd.Checkbox("export", default=False),
                ),
            ],
        )

    @rcrd.modal_listener("eco:form:{owner}:sell")
    @deferred()
    async def on_sell(
        self,
        interaction: rcrd.Interaction,
        owner: int,
        item: str,
        quantity: str,
        price: str,
        export: bool = False,
    ) -> None:
        await self._sell(interaction, owner, "market", item, quantity, price, export)

    @rcrd.modal_listener("eco:form:{owner}:sell.{company}")
    @deferred()
    async def on_company_sell(
        self,
        interaction: rcrd.Interaction,
        owner: int,
        company: int,
        item: str,
        quantity: str,
        price: str,
        export: bool = False,
    ) -> None:
        page = f"company.{company}"
        await self._sell(interaction, owner, page, item, quantity, price, export)

    async def _sell(
        self,
        interaction: rcrd.Interaction,
        owner: int,
        page: str,
        item: str,
        quantity: str,
        price: str,
        export: bool,
    ) -> None:
        company, good = item.split(":", 1)
        async with self.eco.session(interaction) as s:
            info = await self.eco.country(s, interaction)
            kind, seller, account, _ = await self.acting_party(
                s, info, interaction, int(company)
            )
            amount = _whole(quantity, tr("The quantity"))
            value = info.parse(price)
            await market.create_offer(
                s,
                info,
                await self.eco.rules(s, info),
                seller_kind=kind,
                seller_id=seller,
                seller_account=account,
                good_key=good,
                quantity=amount,
                unit_price=value,
                international=export,
                key=self.eco.key(interaction, "of"),
            )
            name = (await catalog.get_goods(s))[good].name
        await self.show(
            interaction,
            owner,
            page,
            tr(
                "🏷️ {quantity:,} × **{good}** for sale at {price} each.",
                quantity=amount,
                good=name,
                price=info.fmt(value),
            ),
        )

    async def create_form(self, interaction: rcrd.Interaction, owner: int) -> None:
        assert interaction.author is not None
        async with self.eco.session(interaction) as s:
            info = await self.eco.country(s, interaction)
            await self.actor(s, info, interaction)
            rules = await self.eco.rules(s, info)
            unlocked = await countries.unlocked_sectors(s, info.id)
            sectors = await catalog.get_sectors(s)
            goods = await catalog.get_goods(s)
        fee = rules["business.createstestion_fee"]
        kinds = [
            rcrd.ChoiceOption(
                tr("Private"),
                CompanyType.PRIVATE,
                description=tr("You own it and can sell shares"),
                default=True,
            ),
            rcrd.ChoiceOption(
                tr("Cooperative"),
                CompanyType.COOPERATIVE,
                description=tr("Partners own it together"),
            ),
        ]
        if info.representative_id == interaction.author.id:
            kinds.append(
                rcrd.ChoiceOption(
                    tr("Public"),
                    CompanyType.PUBLIC,
                    description=tr("The country owns it, and the treasury can fund it"),
                )
            )
        await self._send_form(
            interaction,
            owner,
            "create",
            tr("Start a company"),
            [
                rcrd.Label(
                    tr("Name"),
                    rcrd.TextInput("name", min_length=3, max_length=40),
                    description=tr("Starting a company costs {fee}", fee=info.fmt(fee))
                    if fee
                    else None,
                ),
                rcrd.Label(
                    tr("What does it produce?"),
                    rcrd.StringSelect(
                        "sector",
                        [
                            rcrd.SelectOption(
                                sector.name[:100],
                                key,
                                description=", ".join(
                                    good.name
                                    for good in goods.values()
                                    if good.sector == key
                                )[:100]
                                or None,
                            )
                            for key, sector in sectors.items()
                            if key in unlocked
                        ][:25],
                    ),
                ),
                rcrd.Label(tr("Who owns it?"), rcrd.RadioGroup("kind", kinds)),
            ],
        )

    @rcrd.modal_listener("eco:form:{owner}:create")
    @deferred()
    async def on_create(
        self,
        interaction: rcrd.Interaction,
        owner: int,
        name: str,
        sector: str,
        kind: CompanyType,
    ) -> None:
        assert interaction.author is not None
        async with self.eco.session(interaction) as s:
            info = await self.eco.country(s, interaction)
            citizen_id = account = None
            if kind is CompanyType.PUBLIC:
                government.assert_government(info, interaction.author.id)
            else:
                citizen_id, account = await self.actor(s, info, interaction)
            company_id = await companies.create_company(
                s,
                info,
                await self.eco.rules(s, info),
                citizen_id=citizen_id,
                citizen_account=account,
                name=name.strip(),
                sector=sector,
                company_type=kind,
                key=self.eco.key(interaction, "mk"),
            )
        await self.show(
            interaction,
            owner,
            f"company.{company_id}",
            tr("🎉 Your company is ready. Press **Produce** to make your first goods."),
        )

    async def _managed(
        self, s: AsyncSession, interaction: rcrd.Interaction, company_id: int
    ) -> tuple[CountryInfo, CompanyInfo, int]:
        """Return the country, a company the user can manage, and the account of the user."""
        assert interaction.author is not None
        info = await self.eco.country(s, interaction)
        citizen_id, account = await self.actor(s, info, interaction)
        company = await companies.get_company(s, info, company_id)
        companies.assert_can_manage(info, company, citizen_id, interaction.author.id)
        return info, company, account

    async def produce_form(
        self, interaction: rcrd.Interaction, owner: int, company_id: str
    ) -> None:
        async with self.eco.session(interaction) as s:
            info, company, _ = await self._managed(s, interaction, int(company_id))
            rules = await self.eco.rules(s, info)
            left = await production.max_runs(
                s, rules, info, company.id
            ) - await production.runs_used(s, company.id, info.cycle_now())
            goods = await catalog.get_goods(s)
            stock = {
                key: quantity
                for key, _, quantity in await inventory.listing(
                    s, AccountKind.COMPANY, company.id
                )
            }
            recipes = [
                recipe
                for recipe in (await catalog.get_recipes(s)).values()
                if recipe.sector == company.sector
            ]
        if not recipes:
            raise InvalidInput(tr("This sector has nothing to produce."))

        def possible(recipe: catalog.RecipeData) -> int:
            return min(
                [
                    left,
                    *(stock.get(key, 0) // need for key, need in recipe.inputs.items()),
                ]
            )

        def summary(recipe: catalog.RecipeData) -> str:
            result = _items(recipe.outputs, goods)
            if not recipe.inputs:
                return tr("Makes {goods}", goods=result)
            text = f"{_items(recipe.inputs, goods)} → {result}"
            return (
                text
                if possible(recipe) > 0
                else tr("Not enough supplies: {recipe}", recipe=text)
            )

        # The ones that can be produced now go first.
        recipes.sort(key=lambda recipe: possible(recipe) <= 0)
        await self._send_form(
            interaction,
            owner,
            f"produce.{company.id}",
            tr("Produce at {company}", company=company.name),
            [
                rcrd.Label(
                    tr("What do you want to make?"),
                    rcrd.StringSelect(
                        "recipe",
                        [
                            rcrd.SelectOption(
                                recipe.name[:100],
                                recipe.key,
                                description=summary(recipe)[:100],
                                default=index == 0,
                            )
                            for index, recipe in enumerate(recipes[:25])
                        ],
                    ),
                ),
                rcrd.Label(
                    tr("How many batches?"),
                    rcrd.TextInput("runs", max_length=3, value="1"),
                    description=tr(
                        "You can make {count} more today", count=max(left, 0)
                    ),
                ),
            ],
        )

    @rcrd.modal_listener("eco:form:{owner}:produce.{company_id}")
    @deferred()
    async def on_produce(
        self,
        interaction: rcrd.Interaction,
        owner: int,
        company_id: int,
        recipe: str,
        runs: str,
    ) -> None:
        async with self.eco.session(interaction) as s:
            info, company, _ = await self._managed(s, interaction, company_id)
            result = await production.produce(
                s,
                info,
                await self.eco.rules(s, info),
                company,
                recipe,
                _whole(runs, tr("The number of batches")),
            )
        await self.show(interaction, owner, f"company.{company_id}", f"⚙️ {result}")

    async def hire_form(
        self, interaction: rcrd.Interaction, owner: int, company_id: str
    ) -> None:
        async with self.eco.session(interaction) as s:
            info, company, _ = await self._managed(s, interaction, int(company_id))
            rules = await self.eco.rules(s, info)
        minimum = rules["labor.min_wage_per_hour"]
        await self._send_form(
            interaction,
            owner,
            f"hire.{company.id}",
            tr("Hire for {company}", company=company.name),
            [
                rcrd.Label(
                    tr("Job title"),
                    rcrd.TextInput("title", min_length=3, max_length=48),
                ),
                rcrd.Label(
                    tr("Pay per day"),
                    rcrd.TextInput("wage", max_length=20),
                    description=tr(
                        "The minimum is {minimum} per hour", minimum=info.fmt(minimum)
                    )
                    if minimum
                    else tr("Paid by the company when the day ends"),
                ),
                rcrd.Label(
                    tr("Shifts per day"),
                    rcrd.TextInput("shifts", max_length=2, value="1"),
                    description=tr(
                        "Up to {limit}", limit=rules["labor.max_shifts_per_cycle"]
                    ),
                ),
                rcrd.Label(
                    tr("Hours per shift"),
                    rcrd.TextInput(
                        "hours",
                        max_length=2,
                        value=str(min(4, rules["labor.max_hours_per_shift"])),
                    ),
                    description=tr(
                        "Up to {limit}, and {day} per day",
                        limit=rules["labor.max_hours_per_shift"],
                        day=rules["labor.max_hours_per_cycle"],
                    ),
                ),
                rcrd.Label(
                    tr("How many people?"),
                    rcrd.TextInput("slots", max_length=2, value="1"),
                ),
            ],
        )

    @rcrd.modal_listener("eco:form:{owner}:hire.{company_id}")
    @deferred()
    async def on_hire(
        self,
        interaction: rcrd.Interaction,
        owner: int,
        company_id: int,
        title: str,
        wage: str,
        shifts: str,
        hours: str,
        slots: str,
    ) -> None:
        async with self.eco.session(interaction) as s:
            info, company, _ = await self._managed(s, interaction, company_id)
            await companies.post_job(
                s,
                info,
                await self.eco.rules(s, info),
                company,
                title=title.strip(),
                wage=info.parse(wage),
                shifts=_whole(shifts, tr("The shifts")),
                hours=_whole(hours, tr("The hours")),
                slots=_whole(slots, tr("The number of people")),
            )
        await self.show(
            interaction,
            owner,
            f"company.{company_id}",
            tr("📢 **{title}** is now in the open jobs.", title=title.strip()),
        )

    async def money_form(
        self, interaction: rcrd.Interaction, owner: int, action: str, company_id: str
    ) -> None:
        title, description = map(tr, MONEY_FORMS[action])
        async with self.eco.session(interaction) as s:
            info = await self.eco.country(s, interaction)
            _, account = await self.actor(s, info, interaction)
            company = await companies.get_company(s, info, int(company_id))
            source = {"deposit": account, "fund": info.treasury_id}.get(
                action, company.account_id
            )
            available = await Ledger.balance(s, source)
        await self._send_form(
            interaction,
            owner,
            f"money.{action}.{company.id}",
            title,
            [
                rcrd.Label(
                    tr("Amount"),
                    rcrd.TextInput("amount", max_length=20),
                    description=tr(
                        "{description}, which has {amount}",
                        description=description,
                        amount=info.fmt(available),
                    )
                    if action != "dividend"
                    else tr(
                        "{description}. The company has {amount}",
                        description=description,
                        amount=info.fmt(available),
                    ),
                )
            ],
        )

    @rcrd.modal_listener("eco:form:{owner}:money.{action}.{company_id}")
    @deferred()
    async def on_money(
        self,
        interaction: rcrd.Interaction,
        owner: int,
        action: str,
        company_id: int,
        amount: str,
    ) -> None:
        assert interaction.author is not None
        user_id = interaction.author.id
        async with self.eco.session(interaction) as s:
            info = await self.eco.country(s, interaction)
            citizen_id, account = await self.actor(s, info, interaction)
            company = await companies.get_company(s, info, company_id)
            public = company.company_type is CompanyType.PUBLIC
            value, key = info.parse(amount), self.eco.key(interaction, action)
            if action != "deposit" or not public:
                companies.assert_can_manage(info, company, citizen_id, user_id)
            if action == "deposit":
                await companies.deposit(s, company, account, value, key, user_id)
                notice = tr("💰 You added {amount}.", amount=info.fmt(value))
            elif action == "withdraw":
                target = info.treasury_id if public else account
                await companies.withdraw(s, company, target, value, key, user_id)
                notice = tr("💰 You withdrew {amount}.", amount=info.fmt(value))
            elif action == "dividend":
                count = await companies.pay_dividends(
                    s, info, company, value, key, user_id
                )
                message = (
                    N_("💸 You paid {amount} in dividends to one owner.")
                    if count == 1
                    else N_("💸 You paid {amount} in dividends to {count} owners.")
                )
                notice = tr(message, amount=info.fmt(value), count=count)
            else:
                await government.fund_company(s, info, company, value, key, user_id)
                notice = tr("🏛️ The treasury gave {amount}.", amount=info.fmt(value))
        await self.show(interaction, owner, f"company.{company_id}", notice)

    async def rule_form(
        self, interaction: rcrd.Interaction, owner: int, rule: str
    ) -> None:
        assert interaction.author is not None
        async with self.eco.session(interaction) as s:
            info = await self.eco.country(s, interaction)
            government.assert_government(info, interaction.author.id)
            rules = await self.eco.rules(s, info)
        spec, value = rules.spec(rule), rules[rule]
        shown = describe(spec, value, info.fmt)
        field: rcrd.ModalComponent
        if spec.kind is RuleKind.BOOL:
            field = rcrd.RadioGroup(
                "value",
                [
                    rcrd.ChoiceOption(tr("Yes"), "yes", default=bool(value)),
                    rcrd.ChoiceOption(tr("No"), "no", default=not value),
                ],
            )
        else:
            # Money is written without its symbol, so that it can be read again.
            text = (
                f"{from_minor(int(value), info.decimals):f}"
                if spec.kind is RuleKind.MONEY
                else shown
            )
            field = rcrd.TextInput("value", value=text, max_length=1000)
        await self._send_form(
            interaction,
            owner,
            f"rule.{rule}",
            tr("Change a rule"),
            [
                rcrd.TextDisplay(
                    tr(
                        "{rule}\nNow: **{value}**",
                        rule=spec.description,
                        value=shown[:200],
                    )
                ),
                rcrd.Label(tr("New value"), field),
                rcrd.Label(
                    tr("Who decides?"),
                    rcrd.RadioGroup(
                        "how",
                        [
                            rcrd.ChoiceOption(
                                tr("I do"),
                                "now",
                                description=tr("It changes right away"),
                                default=True,
                            ),
                            rcrd.ChoiceOption(
                                tr("The citizens"),
                                "vote",
                                description=tr("Start a referendum"),
                            ),
                        ],
                    ),
                ),
            ],
        )

    @rcrd.modal_listener("eco:form:{owner}:rule.{rule}")
    @deferred()
    async def on_rule(
        self,
        interaction: rcrd.Interaction,
        owner: int,
        rule: str,
        value: str,
        how: str,
    ) -> None:
        assert interaction.author is not None
        user_id = interaction.author.id
        async with self.eco.session(interaction) as s:
            info = await self.eco.country(s, interaction)
            government.assert_government(info, user_id)
            rules = await self.eco.rules(s, info)
            spec = rules.spec(rule)
            parsed: Any = parse_rule(spec, value, info.decimals)
            shown = describe(spec, parsed, info.fmt)
            if how == "vote":
                await politics.create_proposal(
                    s,
                    info,
                    rules,
                    kind="decree",
                    key=rule,
                    text=value,
                    title=f"{spec.description}: {shown}",
                    proposer=user_id,
                )
            else:
                await set_rule(
                    s,
                    info.id,
                    rule,
                    parsed,
                    author_id=user_id,
                    cycle=info.cycle_now(),
                )
        if how == "vote":
            await self.show(
                interaction, owner, "votes", tr("🗳️ The referendum started.")
            )
        else:
            await self.show(
                interaction,
                owner,
                "rules",
                f"📜 {spec.description}: **{shown[:200]}**",
            )

    # The error handler of the bundle only handles commands.
    for _listener in (
        go,
        open,
        pick,
        do,
        on_found,
        on_appoint,
        on_pay,
        on_buy,
        on_import,
        on_sell,
        on_company_sell,
        on_create,
        on_produce,
        on_hire,
        on_money,
        on_rule,
    ):
        _listener.error(respond_error)
    del _listener

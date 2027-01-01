"""
PikiBot Noncommercial License 1.1.0

(c) Copyright 2026-present, DA-344
"""

from __future__ import annotations

import functools
import logging
import re
from collections.abc import Awaitable, Callable, Iterable
from time import time
from typing import TYPE_CHECKING, Any, Concatenate
from weakref import WeakSet

import msgspec
import rcrd
from rcrd import commands
from rcrd.commands import Choice

from PikiBot.API import Context, PikiBundle, explain_error

from ..core.enums import AccountKind
from ..core.errors import EconomyError, InvalidInput, NoEconomy, NotCitizen
from ..core.i18n import N_, tr
from ..core.runtime import Economy
from ..domain import catalog, companies, countries

if TYPE_CHECKING:
    from sqlalchemy.ext.asyncio import AsyncSession

    from PikiBot.API import Bot

    from ..domain.countries import CountryInfo

_log = logging.getLogger(__name__)

__all__ = (
    "ACCENT_COLOR",
    "COMPONENTS_V2",
    "ERROR_COLOR",
    "NO_PINGS",
    "EcoBundle",
    "answer",
    "button",
    "deferred",
    "economy_card",
    "matching_choices",
    "matching_id_choices",
    "parse_json",
    "private",
    "quiet",
    "reply",
    "respond_error",
    "taxes",
)

type Source = Context | rcrd.Interaction

COMPONENTS_V2 = rcrd.MessageFlags.IS_COMPONENTS_V2
ACCENT_COLOR = 0x11806A
ERROR_COLOR = 0xD83C3E
# Text displays notify the users they mention, unlike embeds.
NO_POLICY = N_("No applicable policy.")
NO_PINGS: dict[str, Any] = {"parse": []}
# The commands with a public loading message, which would make their errors public too.
_public_loading: WeakSet[Context] = WeakSet()


def economy_card(
    text: str, *, title: str | None = None, color: int = ACCENT_COLOR
) -> list[rcrd.MessageComponent]:
    """Build a framed Components V2 card, with an optional heading."""
    body: list[rcrd.MessageComponent] = []
    if title is not None:
        body += [rcrd.TextDisplay(f"## {title}"), rcrd.Separator()]
    body.append(rcrd.TextDisplay(text[:3750]))
    return [rcrd.Container(body, accent_color=color)]


def button(
    action: str,
    owner: int,
    value: str,
    label: str,
    emoji: str | None = None,
    *,
    slot: str = "body",
    style: rcrd.ButtonStyle = rcrd.ButtonStyle.SECONDARY,
    disabled: bool = False,
) -> rcrd.Button:
    """Build a button of the menu.

    Its custom ID has everything the listeners need, so it never expires and works after a restart.
    ``action`` is ``go`` (show a page), ``open`` (show it in a new message) or ``do`` (run an action).
    ``slot`` tells apart buttons that do the same in one message, because custom IDs must be unique.
    """
    return rcrd.Button(
        custom_id=f"eco:{action}:{owner}:{slot}:{value}",
        label=label,
        emoji=emoji,
        style=style,
        disabled=disabled,
    )


async def component_state(interaction: rcrd.Interaction, denied: str) -> dict | None:
    data = await interaction.get_cached_data()
    if data is None or data["expires"] < time():
        await interaction.respond(
            tr("This card expired. Open it again with the original command."),
            ephemeral=True,
        )
        return None
    if interaction.author is None or interaction.author.id != data["user_id"]:
        await interaction.respond(denied, ephemeral=True)
        return None
    return data


def navigation_row(prefix: str, data: dict, index: int, last: int) -> rcrd.ActionRow:
    return rcrd.ActionRow(
        [
            rcrd.Button(
                custom_id=f"{prefix}:previous",
                label=tr("Previous"),
                emoji="◀️",
                style=rcrd.ButtonStyle.SECONDARY,
                disabled=index == 0,
                cache_data=data,
            ),
            rcrd.Button(
                custom_id=f"{prefix}:next",
                label=tr("Next"),
                emoji="▶️",
                style=rcrd.ButtonStyle.PRIMARY,
                disabled=index == last,
                cache_data=data,
            ),
            rcrd.Button(
                custom_id=f"{prefix}:close",
                label=tr("Close"),
                emoji="✖️",
                style=rcrd.ButtonStyle.SECONDARY,
                cache_data=data,
            ),
        ]
    )


async def reply(
    ctx: Context,
    text: str,
    *,
    title: str | None = None,
    page: tuple[str, str] = ("home", N_("Open menu")),
    **kwargs: Any,
) -> None:
    """Respond with a card and a button that opens the page of the menu where the user can continue.

    ``page`` has the page and the label of the button, which is translated here.
    """
    value, label = page
    await ctx.respond(
        components=[
            *economy_card(text, title=title),
            rcrd.ActionRow([button("open", ctx.author.id, value, tr(label), "💠")]),
        ],
        flags=COMPONENTS_V2,
        allowed_mentions=NO_PINGS,
        **kwargs,
    )


async def answer(source: Source, **kwargs: Any) -> None:
    """Send a new message for a command, or for a button or form that was deferred."""
    if isinstance(source, rcrd.Interaction):
        await source.followup(**kwargs)
    else:
        await source.respond(**kwargs)


def private[F: Callable[..., Any]](func: F) -> F:
    """Mark a command whose response is only visible to the user, so that it is deferred like that."""
    func.__eco_private__ = True  # ty: ignore[missing-attribute]
    return func


def deferred[**P](
    *, thinking: bool = False
) -> Callable[
    [Callable[Concatenate[Any, rcrd.Interaction, P], Awaitable[None]]],
    Callable[Concatenate[Any, rcrd.Interaction, P], Awaitable[None]],
]:
    """Acknowledge a button or a form before running it, because the database can take longer than the time to answer.

    The function can only use ``edit_original_response`` and ``followup``, and cannot open forms.
    ``thinking`` is for the ones that always respond with a new message.
    """

    def decorator(
        func: Callable[Concatenate[Any, rcrd.Interaction, P], Awaitable[None]],
    ) -> Callable[Concatenate[Any, rcrd.Interaction, P], Awaitable[None]]:
        @functools.wraps(func)
        async def wrapper(
            self: Any,
            interaction: rcrd.Interaction,
            /,
            *args: P.args,
            **kwargs: P.kwargs,
        ) -> None:
            await interaction.defer(ephemeral=thinking, thinking=thinking)
            try:
                await func(self, interaction, *args, **kwargs)
            except Exception as error:
                await respond_error(interaction, error, deferred=True)

        return wrapper

    return decorator


async def respond_error(
    source: Source, error: Exception, *, deferred: bool = False
) -> None:
    """Explain an error, with a button that solves it when there is one.

    ``deferred`` is for interactions that were already deferred, which can only be followed up.
    """
    assert source.author is not None
    owner, primary = source.author.id, rcrd.ButtonStyle.PRIMARY
    row: list[rcrd.Button] = []
    if isinstance(error, NoEconomy):
        row = [
            button("open", owner, "home", tr("Set up the economy"), "🏛️", style=primary)
        ]
    elif isinstance(error, NotCitizen):
        row = [button("do", owner, "join", tr("Join the economy"), "👋", style=primary)]
    if isinstance(error, EconomyError):
        text = f"❌ {error}"
    else:
        _log.error("Unexpected economy error", exc_info=error)
        text = tr("❌ Something went wrong. The error has been logged.")
    components = economy_card(text, color=ERROR_COLOR)
    if row:
        components.append(rcrd.ActionRow(row))
    if isinstance(source, Context) and source in _public_loading:
        _public_loading.discard(source)
        assert source.interaction is not None
        await source.interaction.delete_original_response()
    send = (
        source.followup
        if deferred and isinstance(source, rcrd.Interaction)
        else source.respond
    )
    await send(
        components=components,
        flags=COMPONENTS_V2,
        allowed_mentions=NO_PINGS,
        ephemeral=True,
    )


def taxes(explanation: str) -> str:
    """The policies that changed a price, on their own line, or nothing if there are none."""
    return "" if explanation == tr(NO_POLICY) else f"\n{explanation}"


def matching_choices(current: str, entries: Iterable[tuple[str, str]]) -> list[Choice]:
    query = current.casefold()
    return [
        Choice(name=label[:100], value=value)
        for label, value in entries
        if query in label.casefold() or query in value.casefold()
    ][:25]


def matching_id_choices(
    current: str, entries: Iterable[tuple[str, int]]
) -> list[Choice]:
    """Suggest objects by name, so that nobody has to know their ID."""
    query = current.casefold()
    return [
        Choice(name=label[:100], value=value)
        for label, value in entries
        if query in label.casefold() or query == str(value)
    ][:25]


def quiet[**P](
    func: Callable[P, Awaitable[list[Choice]]],
) -> Callable[P, Awaitable[list[Choice]]]:
    """Suggest nothing if the economy is not available, because autocomplete cannot show errors."""

    @functools.wraps(func)
    async def wrapper(*args: P.args, **kwargs: P.kwargs) -> list[Choice]:
        try:
            return await func(*args, **kwargs)
        except EconomyError:
            return []

    return wrapper


def parse_json(text: str) -> Any:
    """Decode a JSON object (optionally inside a Markdown code fence) using ``msgspec``."""
    cleaned = re.sub(r"^```(?:json)?\s*|\s*```$", "", text.strip())
    try:
        return msgspec.json.decode(cleaned, type=dict[str, Any])
    except (msgspec.DecodeError, msgspec.ValidationError) as exc:
        raise InvalidInput(tr("Invalid JSON: {error}", error=exc)) from None


class EcoBundle(PikiBundle):
    """Base class for bundles, providing access to ``Economy`` and consistent business-error handling."""

    def __init__(self, bot: Bot, economy: Economy) -> None:
        self.bot = bot
        self._eco = economy  # Injected through the constructor; no attributes are added to the bot.

    @property
    def eco(self) -> Economy:
        return self._eco

    @rcrd.before_invoke
    async def defer_command(self, ctx: Context) -> None:
        """Acknowledge slash commands, because the database can take longer than the time to answer."""
        if ctx.interaction is None:
            return
        ephemeral = getattr(ctx.command.callback, "__eco_private__", False)
        await ctx.defer(ephemeral=ephemeral)
        if not ephemeral:
            _public_loading.add(ctx)

    @rcrd.error_handler
    async def bundle_command_error(self, ctx: Context, error: Exception) -> None:
        if isinstance(error, commands.UsageError):
            await ctx.respond(explain_error(error, ctx), ephemeral=True)
            return
        await respond_error(ctx, error)

    async def sector_choices(
        self,
        interaction: rcrd.Interaction,
        current: str,
        *,
        unlocked_only: bool = True,
    ) -> list[Choice]:
        if interaction.guild_id is None:
            return []
        try:
            async with self.eco.session(interaction) as s:
                info = await self.eco.country(s, interaction)
                sectors = await catalog.get_sectors(s)
                unlocked = await countries.unlocked_sectors(s, info.id)
        except EconomyError:
            return []

        query = current.casefold()
        return [
            Choice(name=f"{sector.name} ({key})"[:100], value=key)
            for key, sector in sectors.items()
            if (not unlocked_only or key in unlocked)
            and (query in key.casefold() or query in sector.name.casefold())
            and (
                unlocked_only
                or (key not in unlocked and set(sector.requires) <= unlocked)
            )
        ][:25]

    async def catalog_choices(
        self,
        interaction: rcrd.Interaction,
        current: str,
        catalog_name: str,
    ) -> list[Choice]:
        if interaction.guild_id is None:
            return []
        try:
            async with self.eco.session(interaction) as s:
                entries = {
                    "goods": catalog.get_goods,
                    "recipes": catalog.get_recipes,
                    "projects": catalog.get_projects,
                }[catalog_name]
                values = await entries(s)
        except EconomyError:
            return []
        return matching_choices(
            current, ((f"{value.name} ({key})", key) for key, value in values.items())
        )

    async def rule_choices(
        self, interaction: rcrd.Interaction, current: str
    ) -> list[Choice]:
        if interaction.guild_id is None:
            return []
        try:
            async with self.eco.session(interaction) as s:
                info = await self.eco.country(s, interaction)
                rules = await self.eco.rules(s, info)
        except EconomyError:
            return []
        return matching_choices(
            current,
            ((f"{key}: {spec.description}", key) for key, spec in rules.specs.items()),
        )

    async def company_choices(
        self,
        interaction: rcrd.Interaction,
        current: int,
        *,
        include_personal: bool = False,
    ) -> list[Choice]:
        if interaction.guild_id is None:
            return []
        try:
            async with self.eco.session(interaction) as s:
                info = await self.eco.country(s, interaction)
                entries = await companies.list_companies(s, info)
        except EconomyError:
            return []

        query = str(current or "")
        choices = [
            Choice(name=f"{name} (#{company_id})"[:100], value=company_id)
            for company_id, name, *_ in entries
            if not current
            or query in str(company_id)
            or query.casefold() in name.casefold()
        ]
        if include_personal and (not current or "personal" in query.casefold()):
            choices.insert(0, Choice(name=tr("Personal inventory (#0)"), value=0))
        return choices[:25]

    async def actor(
        self, s: AsyncSession, info: CountryInfo, ctx: Source
    ) -> tuple[int, int]:
        assert ctx.author is not None
        return await countries.get_citizen(s, info, ctx.author.id)

    async def other_citizen(
        self, s: AsyncSession, info: CountryInfo, member: rcrd.Member
    ) -> tuple[int, int]:
        """Like :meth:`actor`, for a member chosen by the user."""
        try:
            return await countries.get_citizen(s, info, member.id)
        except NotCitizen:
            raise InvalidInput(
                tr(
                    "{member} has not joined the economy yet.",
                    member=member.display_name,
                )
            ) from None

    async def acting_party(
        self, s: AsyncSession, info: CountryInfo, ctx: Source, company_id: int
    ) -> tuple[AccountKind, int, int, str]:
        """Resolve the acting party: the citizen (``company_id=0``) or a company the user can manage.

        Returns ``(kind, id, account_id, label)``.
        """
        assert ctx.author is not None
        cid, acc = await self.actor(s, info, ctx)
        if not company_id:
            return AccountKind.CITIZEN, cid, acc, tr("you")
        company = await companies.get_company(s, info, company_id)
        companies.assert_can_manage(info, company, cid, ctx.author.id)
        return AccountKind.COMPANY, company.id, company.account_id, company.name

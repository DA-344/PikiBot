"""
PikiBot Noncommercial License 1.1.0

(c) Copyright 2026-present, DA-344
"""

from __future__ import annotations

import re
from typing import TYPE_CHECKING, Any

import rcrd
from rcrd.commands import UsageError

from PikiBot.API import (
    ELEVATED_PERMISSIONS,
    Context,
    Database,
    PikiBundle,
    PikiDuet,
    context_menu,
    group,
)

from ..core import store, views
from ..core.durations import DAY, parse_duration
from ..core.errors import GiveawayError
from ..core.options import MAX_ROLES, MAX_TICKETS, MAX_WINNERS, Options, Perk, is_emoji
from ..core.runtime import Giveaways
from ..core.store import GiveawayInfo, Status
from . import forms
from .base import answered, respond_error, show, tell

if TYPE_CHECKING:
    from PikiBot.API import Bot

__all__ = ("PanelBundle",)

_P = rcrd.Permissions


def _number(text: str, name: str, maximum: int, minimum: int = 0) -> int:
    text = re.sub(r"[\s.,]", "", text)
    if not text:
        return 0
    if not text.isdecimal() or not minimum <= int(text) <= maximum:
        raise GiveawayError(f"{name} has to be a number from {minimum} to {maximum:,}.")
    return int(text)


async def _allowed(member: rcrd.Member, permission: rcrd.Permissions) -> bool:
    """Whether someone has a permission in the server."""
    permissions = member.permissions
    if permissions is None:  # it is only sent with interactions
        permissions = await member.fetch_permissions()
    return bool(permissions & (permission | _P.ADMINISTRATOR))


def _prize(text: str) -> str:
    prize = " ".join(text.split())
    if not 0 < len(prize) <= 200:
        raise GiveawayError("The prize needs between 1 and 200 characters.")
    return prize


class _StartCommand(PikiDuet):
    """Lets people write the prize without quotes in a message, with the number of winners before it."""

    async def invoke_text(
        self, client: rcrd.Client, message: rcrd.Message, text: str
    ) -> None:
        found = re.fullmatch(r'\s*(\S+)\s+(?:(\d{1,3})w?\s+)?([^"\s].*)', text, re.S)
        if found is not None:
            duration, winners, prize = found.groups()
            prize = prize.strip().replace('"', "\N{RIGHT DOUBLE QUOTATION MARK}")
            text = f'{duration} "{prize}" {winners or 1}'
        await super().invoke_text(client, message, text)


class PanelBundle(
    PikiBundle, name="Giveaways", contexts=[rcrd.InteractionContextType.GUILD]
):
    """Create giveaways and manage them, without having to copy any ID."""

    def __init__(self, bot: Bot, giveaways: Giveaways) -> None:
        self.bot = bot
        self.giveaways = giveaways

    # -- permissions

    async def require_manager(
        self, source: Context | rcrd.Interaction
    ) -> tuple[int, rcrd.Member]:
        """Check that someone can manage the giveaways of the server they are in."""
        guild_id, member = source.guild_id, source.member
        if guild_id is None or member is None:
            raise GiveawayError("Giveaways only work in servers.")
        if not Database.is_initialized():
            raise GiveawayError(
                "The database is not available yet. Try again in a few seconds."
            )
        if not await _allowed(member, _P.MANAGE_GUILD):
            managers = (await store.settings(guild_id)).manager_roles
            user = source.author
            owner = user is not None and await self.bot.is_owner(user)
            if not owner and not managers & set(member.roles):
                raise GiveawayError(
                    "Only the giveaway managers can do this. You need the Manage Server permission, or a role chosen in the settings of `/giveaway panel`."
                )
        return guild_id, member

    async def _require_admin(self, interaction: rcrd.Interaction) -> int:
        """Check who can choose the managers, which are not the managers themselves."""
        guild_id, member = await self.require_manager(interaction)
        if not await _allowed(member, _P.MANAGE_GUILD):
            raise GiveawayError(
                "You need the Manage Server permission to change the settings."
            )
        return guild_id

    async def _top_role(self, guild_id: int, member: rcrd.Member) -> int:
        """The position of the highest role of a member."""
        found = [await self.giveaways.role(guild_id, role) for role in member.roles]
        return max((role.position for role in found if role is not None), default=0)

    async def _check_win_roles(
        self, guild_id: int, member: rcrd.Member, roles: list[rcrd.Role]
    ) -> None:
        """Do not let anyone give, through a giveaway, a role that they could not give themselves."""
        if not roles:
            return
        if not await _allowed(member, _P.MANAGE_ROLES):
            raise GiveawayError("You need the Manage Roles permission to give roles.")
        cache: Any = self.bot.cache
        guild, user = cache.guild(guild_id), self.bot.user
        limit = await self._top_role(guild_id, member)
        if guild is not None and guild.owner_id == member.id:
            limit = 10**6
        own = 10**6
        if user is not None:
            me = await self.bot.http.fetch_member(guild_id, user.id)
            own = await self._top_role(guild_id, me)
        for role in roles:
            if role.managed or role.id == guild_id:
                raise GiveawayError(f"{role.mention} cannot be given to anyone.")
            if role.permissions & ELEVATED_PERMISSIONS:
                raise GiveawayError(
                    f"{role.mention} can moderate the server, so it cannot be a prize."
                )
            if role.position >= limit:
                raise GiveawayError(f"{role.mention} is not below your highest role.")
            if role.position >= own:
                raise GiveawayError(
                    f"I cannot give {role.mention}. Drag my role above it in the settings of the server."
                )

    # -- commands

    @rcrd.error_handler
    async def on_command_error(self, ctx: Any, error: Exception) -> None:
        if isinstance(error, (UsageError, GiveawayError)):
            await ctx.respond(
                components=views.card(f"❌ {error}", views.ERROR_COLOR),
                flags=views.COMPONENTS_V2,
                allowed_mentions=views.NO_PINGS,
                ephemeral=True,
            )
            return
        raise error

    @group(
        "giveaway", "Giveaways of this server", fallback="panel", aliases=("giveaways",)
    )
    async def giveaway(self, ctx: Context) -> None:
        """Open the panel of the giveaways, where everything can be done."""
        guild_id, _ = await self.require_manager(ctx)
        await ctx.defer(ephemeral=True)
        await ctx.respond(
            components=views.hub(await store.list_guild(guild_id), 0),
            flags=views.COMPONENTS_V2,
            allowed_mentions=views.NO_PINGS,
            ephemeral=True,
        )

    async def _quick(
        self,
        source: Context | rcrd.Interaction,
        duration: str,
        prize: str,
        winners: int,
        channel_id: int | None = None,
    ) -> GiveawayInfo:
        guild_id, member = await self.require_manager(source)
        channel_id = channel_id or source.channel_id
        if channel_id is None:
            raise GiveawayError("Choose a channel.")
        if not 1 <= winners <= MAX_WINNERS:
            raise GiveawayError(f"There can be from 1 to {MAX_WINNERS} winners.")
        giveaway_id = await store.create(
            guild_id=guild_id,
            channel_id=channel_id,
            host_id=member.id,
            prize=_prize(prize),
            duration=parse_duration(duration),
            winners=winners,
        )
        return await self._start(giveaway_id, guild_id)

    @giveaway.duet(name="start", cls=_StartCommand)
    async def quick_start(
        self,
        ctx: Context,
        duration: str,
        prize: str,
        winners: int = 1,
        channel: rcrd.TextChannel | rcrd.AnnouncementChannel | None = None,
    ) -> None:
        """Start a simple giveaway right away.

        In a message, the number of winners can go before the prize:
        ``giveaway start 2h 3 Discord Nitro``

        Parameters
        ----------
        duration:
            How long it lasts, like 30m, 2h or 3 days
        prize:
            What the winners get
        winners:
            How many people win. It is one by default
        channel:
            Where people enter. It is this channel by default
        """
        options = duration, prize, winners, channel.id if channel else None
        if ctx.interaction is not None:
            await self._quick_panel(ctx.interaction, *options)
            return
        # There is nothing to say if it worked, as the giveaway is already in the channel.
        info = await self._quick(ctx, *options)
        if info.status == Status.DRAFT:
            await store.remove(info.id, info.guild_id)
            raise GiveawayError(info.problem or "It could not start.")

    @answered(new=True)
    async def _quick_panel(
        self,
        interaction: rcrd.Interaction,
        duration: str,
        prize: str,
        winners: int,
        channel_id: int | None,
    ) -> None:
        """Start a giveaway, and show the panel to manage it to whoever started it."""
        info = await self._quick(interaction, duration, prize, winners, channel_id)
        if info.status == Status.DRAFT:
            parts = views.editor(info)
        else:
            parts = views.manage(info, f"🚀 The giveaway is in <#{info.channel_id}>.")
        await tell(interaction, parts)

    @context_menu("Manage giveaway")
    async def manage_message(
        self, interaction: rcrd.Interaction, message: rcrd.Message
    ) -> None:
        guild_id, _ = await self.require_manager(interaction)
        giveaway_id = await store.find_by_message(message.id, guild_id)
        if giveaway_id is None:
            raise GiveawayError("That message is not a giveaway.")
        await interaction.respond(
            components=views.manage(await store.get(giveaway_id, guild_id)),
            flags=views.COMPONENTS_V2,
            allowed_mentions=views.NO_PINGS,
            ephemeral=True,
        )

    # -- the list and the settings

    @rcrd.component_listener("gw:hub:{page}")
    @answered()
    async def hub(self, interaction: rcrd.Interaction, page: int) -> None:
        guild_id, _ = await self.require_manager(interaction)
        await show(interaction, views.hub(await store.list_guild(guild_id), page))

    async def _show_settings(
        self, interaction: rcrd.Interaction, guild_id: int, notice: str | None = None
    ) -> None:
        found = await store.settings(guild_id)
        await show(
            interaction,
            views.settings_panel(
                sorted(found.manager_roles),
                found.blocked_users,
                found.defaults != Options(),
                notice,
            ),
        )

    @rcrd.component_listener("gw:settings:0")
    @answered()
    async def settings(self, interaction: rcrd.Interaction) -> None:
        guild_id, _ = await self.require_manager(interaction)
        await self._show_settings(interaction, guild_id)

    @rcrd.component_listener("gw:managers")
    @answered()
    async def set_managers(
        self, interaction: rcrd.Interaction, select: rcrd.RoleSelect
    ) -> None:
        guild_id = await self._require_admin(interaction)
        roles = {int(value) for value in interaction.values} - {guild_id}  # everyone
        await store.set_manager_roles(guild_id, roles)
        await self._show_settings(interaction, guild_id, "✅ Saved.")

    @rcrd.component_listener("gw:blocked")
    @answered()
    async def set_blocked(
        self, interaction: rcrd.Interaction, select: rcrd.UserSelect
    ) -> None:
        guild_id, _ = await self.require_manager(interaction)
        await store.toggle_blocked(guild_id, map(int, interaction.values))
        await self._show_settings(interaction, guild_id, "✅ Saved.")

    @rcrd.component_listener("gw:reset:0")
    @answered()
    async def reset_defaults(self, interaction: rcrd.Interaction) -> None:
        guild_id, _ = await self.require_manager(interaction)
        await store.set_defaults(guild_id, None)
        await self._show_settings(
            interaction, guild_id, "✅ New giveaways will start from scratch."
        )

    # -- creating

    @rcrd.component_listener("gw:new:0")
    async def new_form(self, interaction: rcrd.Interaction) -> None:
        try:
            await self.require_manager(interaction)
            await interaction.send_modal(
                "gw:create",
                "New giveaway",
                [
                    rcrd.Label(
                        "What is the prize?", rcrd.TextInput("prize", max_length=200)
                    ),
                    rcrd.Label(
                        "How long does it last?",
                        rcrd.TextInput("duration", max_length=40, value="1 day"),
                        description="For example: 30m, 2h 30m, 3 days",
                    ),
                    rcrd.Label(
                        "How many winners?",
                        rcrd.TextInput("winners", max_length=2, value="1"),
                        description="You can change everything else before it starts",
                    ),
                ],
            )
        except GiveawayError as error:
            await respond_error(interaction, error, deferred=False)

    @rcrd.modal_listener("gw:create")
    @answered()
    async def on_create(
        self, interaction: rcrd.Interaction, prize: str, duration: str, winners: str
    ) -> None:
        guild_id, member = await self.require_manager(interaction)
        if interaction.channel_id is None:
            raise GiveawayError("Giveaways only work in servers.")
        giveaway_id = await store.create(
            guild_id=guild_id,
            channel_id=interaction.channel_id,
            host_id=member.id,
            prize=_prize(prize),
            duration=parse_duration(duration),
            winners=_number(winners, "The number of winners", MAX_WINNERS, 1),
        )
        await show(interaction, views.editor(await store.get(giveaway_id)))

    async def _start(
        self, giveaway_id: int, guild_id: int, *, now: bool = False
    ) -> GiveawayInfo:
        """Start a giveaway or schedule it. It goes back to being a draft if it cannot be sent."""
        await store.launch(giveaway_id, guild_id, now=now)
        await self.giveaways.run(giveaway_id)
        self.giveaways.wake()
        info = await store.get(giveaway_id, guild_id)
        if info.status == Status.CANCELLED and info.message_id is None:
            await store.redraft(giveaway_id, guild_id)
            info = await store.get(giveaway_id, guild_id)
        return info

    @rcrd.component_listener("gw:launch:{giveaway_id}")
    @answered()
    async def launch(self, interaction: rcrd.Interaction, giveaway_id: int) -> None:
        guild_id, _ = await self.require_manager(interaction)
        info = await self._start(giveaway_id, guild_id)
        if info.status == Status.DRAFT:
            await show(interaction, views.editor(info))
            return
        notice = (
            f"🗓️ It will start {views.when(info.starts_at)} in <#{info.channel_id}>."
            if info.status == Status.SCHEDULED
            else f"🚀 The giveaway is in <#{info.channel_id}>."
        )
        await show(interaction, views.manage(info, notice))

    @rcrd.component_listener("gw:default:{giveaway_id}")
    @answered()
    async def save_default(
        self, interaction: rcrd.Interaction, giveaway_id: int
    ) -> None:
        guild_id, _ = await self.require_manager(interaction)
        info = await store.get(giveaway_id, guild_id)
        await store.set_defaults(guild_id, info.options)
        await show(
            interaction,
            views.editor(info, "📌 New giveaways will start with these settings."),
        )

    @rcrd.component_listener("gw:discard:{giveaway_id}")
    @answered()
    async def discard(self, interaction: rcrd.Interaction, giveaway_id: int) -> None:
        guild_id, _ = await self.require_manager(interaction)
        info = await store.get(giveaway_id, guild_id)
        if info.status == Status.DRAFT:
            await store.remove(giveaway_id, guild_id)
        await show(interaction, views.hub(await store.list_guild(guild_id), 0))

    @rcrd.component_listener("gw:channel:{giveaway_id}")
    @answered()
    async def set_channel(
        self,
        interaction: rcrd.Interaction,
        select: rcrd.ChannelSelect,
        giveaway_id: int,
    ) -> None:
        guild_id, _ = await self.require_manager(interaction)
        info = await store.get(giveaway_id, guild_id)
        if info.status not in (Status.DRAFT, Status.SCHEDULED):
            raise GiveawayError("The channel cannot be changed after it starts.")
        await store.edit(giveaway_id, guild_id, channel_id=int(interaction.values[0]))
        await show(interaction, views.editor(await store.get(giveaway_id, guild_id)))

    # -- editing

    @rcrd.component_listener("gw:edit:{giveaway_id}:{section}")
    async def edit(
        self, interaction: rcrd.Interaction, giveaway_id: int, section: str
    ) -> None:
        if section not in forms.SECTIONS:
            await self._open_editor(interaction, giveaway_id)
            return
        try:
            guild_id, _ = await self.require_manager(interaction)
            title, fields = forms.SECTIONS[section](
                await store.get(giveaway_id, guild_id)
            )
            await interaction.send_modal(
                f"gw:form:{giveaway_id}:{section}", title, fields
            )
        except GiveawayError as error:
            await respond_error(interaction, error, deferred=False)

    @answered()
    async def _open_editor(
        self, interaction: rcrd.Interaction, giveaway_id: int
    ) -> None:
        guild_id, _ = await self.require_manager(interaction)
        await show(interaction, views.editor(await store.get(giveaway_id, guild_id)))

    async def _save(
        self,
        interaction: rcrd.Interaction,
        giveaway_id: int,
        options: dict[str, Any] | None = None,
        **values: Any,
    ) -> None:
        assert interaction.guild_id is not None
        await store.edit(giveaway_id, interaction.guild_id, options=options, **values)
        self.giveaways.wake()
        info = await store.get(giveaway_id, interaction.guild_id)
        await show(interaction, views.editor(info))

    @rcrd.modal_listener("gw:form:{giveaway_id}:prize")
    @answered()
    async def on_prize(
        self,
        interaction: rcrd.Interaction,
        giveaway_id: int,
        prize: str,
        winners: str,
        description: str = "",
        kind: str | None = None,
    ) -> None:
        guild_id, _ = await self.require_manager(interaction)
        info = await store.get(giveaway_id, guild_id)
        options = None
        if kind is not None and info.status == Status.DRAFT:
            options = {"drop": kind == "drop"}
        await self._save(
            interaction,
            giveaway_id,
            options,
            prize=_prize(prize),
            description=description.strip()[:1000],
            winners=_number(winners, "The number of winners", MAX_WINNERS, 1),
        )

    @rcrd.modal_listener("gw:form:{giveaway_id}:time")
    @answered()
    async def on_time(
        self,
        interaction: rcrd.Interaction,
        giveaway_id: int,
        duration: str,
        repeat: int = 0,
        starts_in: str = "",
    ) -> None:
        guild_id, _ = await self.require_manager(interaction)
        info = await store.get(giveaway_id, guild_id)
        starts = parse_duration(starts_in) if starts_in.strip() else 0
        if info.status == Status.SCHEDULED and not starts:
            raise GiveawayError(
                "Write when it starts, or press **Start now** in its panel."
            )
        await self._save(
            interaction,
            giveaway_id,
            {"repeat": repeat},
            time_left=parse_duration(duration),
            starts_in=starts,
        )

    @rcrd.modal_listener("gw:form:{giveaway_id}:look")
    @answered()
    async def on_look(
        self,
        interaction: rcrd.Interaction,
        giveaway_id: int,
        color: int,
        emoji: str = "",
        image: str = "",
        ping: rcrd.Role | None = None,
    ) -> None:
        _, member = await self.require_manager(interaction)
        emoji, image = emoji.strip() or "🎉", image.strip()
        if not is_emoji(emoji):
            raise GiveawayError(
                "That is not an emoji. To use one of this server, write a backslash before it in a message and copy the result."
            )
        if image and not re.fullmatch(r"https://[^\s.]+\.\S+", image):
            raise GiveawayError(
                "The image has to be a link that starts with `https://`."
            )
        if ping is not None and not ping.mentionable:
            if not await _allowed(member, _P.MENTION_EVERYONE):
                raise GiveawayError(
                    f"You do not have permission to mention {ping.mention}."
                )
        await self._save(
            interaction,
            giveaway_id,
            {
                "color": color,
                "emoji": emoji,
                "image": image,
                "ping_role": ping.id if ping else 0,
            },
        )

    @rcrd.modal_listener("gw:form:{giveaway_id}:roles")
    @answered()
    async def on_roles(
        self,
        interaction: rcrd.Interaction,
        giveaway_id: int,
        required: list[rcrd.Role],
        blocked: list[rcrd.Role],
        bypass: list[rcrd.Role],
        match: str = "any",
    ) -> None:
        await self.require_manager(interaction)
        needed = {role.id for role in required}
        both = [role.mention for role in blocked if role.id in needed]
        if both:
            raise GiveawayError(
                f"{', '.join(both)} cannot be needed and forbidden at the same time."
            )
        await self._save(
            interaction,
            giveaway_id,
            {
                "required_roles": [role.id for role in required],
                "required_all": match == "all" and len(required) > 1,
                "blocked_roles": [role.id for role in blocked],
                "bypass_roles": [role.id for role in bypass],
            },
        )

    @rcrd.modal_listener("gw:form:{giveaway_id}:rules")
    @answered()
    async def on_rules(
        self,
        interaction: rcrd.Interaction,
        giveaway_id: int,
        messages: str = "",
        member_days: str = "",
        account_days: str = "",
        win_days: str = "",
        boosting: bool = False,
    ) -> None:
        await self.require_manager(interaction)
        await self._save(
            interaction,
            giveaway_id,
            {
                "messages": _number(messages, "The amount of messages", 100_000),
                "member_days": _number(member_days, "The days in the server", 3650),
                "account_days": _number(account_days, "The age of the account", 3650),
                "win_days": _number(win_days, "The days without winning", 3650),
                "boosting": boosting,
            },
        )

    @rcrd.modal_listener("gw:form:{giveaway_id}:perks")
    @answered()
    async def on_perks(
        self,
        interaction: rcrd.Interaction,
        giveaway_id: int,
        roles: list[rcrd.Role],
        tickets: str,
        claim: str = "",
    ) -> None:
        guild_id, _ = await self.require_manager(interaction)
        info = await store.get(giveaway_id, guild_id)
        amount = _number(tickets, "The amount of tickets", MAX_TICKETS)
        extra = parse_duration(claim, maximum=30 * DAY) if claim.strip() else 0
        chosen = {role.id for role in roles}
        perks = [perk for perk in info.options.perks if perk.role not in chosen]
        if amount or extra:
            perks += [Perk(role.id, amount, extra) for role in roles]
        if len(perks) > MAX_ROLES:
            raise GiveawayError(
                f"There can be at most {MAX_ROLES} roles with extra tickets."
            )
        await self._save(interaction, giveaway_id, {"perks": perks})

    @rcrd.modal_listener("gw:form:{giveaway_id}:winners")
    @answered()
    async def on_winners(
        self,
        interaction: rcrd.Interaction,
        giveaway_id: int,
        win_roles: list[rcrd.Role],
        claim: str = "",
        dm: bool = False,
        win_message: str = "",
    ) -> None:
        guild_id, member = await self.require_manager(interaction)
        info = await store.get(giveaway_id, guild_id)
        # The ones that were already there may have been chosen by someone with more permissions.
        added = [role for role in win_roles if role.id not in info.options.win_roles]
        await self._check_win_roles(guild_id, member, added)
        await self._save(
            interaction,
            giveaway_id,
            {
                "win_roles": [role.id for role in win_roles],
                "claim": parse_duration(claim, minimum=60, maximum=30 * DAY)
                if claim.strip()
                else 0,
                "dm": dm,
                "win_message": win_message.strip(),
            },
        )

    # -- managing

    @rcrd.component_listener("gw:manage:{giveaway_id}")
    @answered()
    async def manage(self, interaction: rcrd.Interaction, giveaway_id: int) -> None:
        guild_id, _ = await self.require_manager(interaction)
        await show(interaction, views.manage(await store.get(giveaway_id, guild_id)))

    @rcrd.component_listener("gw:do:{giveaway_id}:{action}")
    async def do(
        self, interaction: rcrd.Interaction, giveaway_id: int, action: str
    ) -> None:
        if action != "reroll":
            await self._do(interaction, giveaway_id, action)
            return
        try:
            guild_id, _ = await self.require_manager(interaction)
            info = await store.get(giveaway_id, guild_id)
            if not info.current:
                raise GiveawayError("Nobody won this giveaway.")
            title, fields = forms.reroll(info)
            await interaction.send_modal(f"gw:reroll:{giveaway_id}", title, fields)
        except GiveawayError as error:
            await respond_error(interaction, error, deferred=False)

    @answered()
    async def _do(
        self, interaction: rcrd.Interaction, giveaway_id: int, action: str
    ) -> None:
        guild_id, member = await self.require_manager(interaction)
        notice = None
        match action:
            case "end" | "cancel" | "delete":
                info = await store.get(giveaway_id, guild_id)
                await show(interaction, views.manage(info, confirm=action))
                return
            case "end!":
                await store.end(giveaway_id, guild_id)
                notice = "🏁 The giveaway has ended."
            case "cancel!":
                await store.cancel(giveaway_id, guild_id)
                notice = "🚫 The giveaway was cancelled."
            case "pause":
                await store.pause(giveaway_id, guild_id)
                notice = "⏸️ Nobody can enter until you resume it, and the time does not pass."
            case "resume":
                await store.resume(giveaway_id, guild_id)
                notice = "▶️ The giveaway goes on."
            case "start":
                info = await self._start(giveaway_id, guild_id, now=True)
                if info.status == Status.DRAFT:
                    await show(interaction, views.editor(info))
                    return
                notice = f"🚀 The giveaway is in <#{info.channel_id}>."
            case "copy":
                copied = await store.copy(giveaway_id, guild_id, member.id)
                await show(interaction, views.editor(await store.get(copied, guild_id)))
                return
            case "delete!":
                await store.remove(giveaway_id, guild_id)
                found = await store.list_guild(guild_id)
                await show(
                    interaction, views.hub(found, 0, "🗑️ The giveaway was deleted.")
                )
                return
        await self.giveaways.run(giveaway_id)
        self.giveaways.wake()
        await show(
            interaction, views.manage(await store.get(giveaway_id, guild_id), notice)
        )

    @rcrd.modal_listener("gw:reroll:{giveaway_id}")
    @answered()
    async def on_reroll(
        self, interaction: rcrd.Interaction, giveaway_id: int, chosen: list[int]
    ) -> None:
        guild_id, _ = await self.require_manager(interaction)
        before = {
            winner.id for winner in (await store.get(giveaway_id, guild_id)).chosen
        }
        await store.reroll(giveaway_id, guild_id, chosen)
        await self.giveaways.run(giveaway_id)
        info = await store.get(giveaway_id, guild_id)
        new = [winner.mention for winner in info.current if winner.id not in before]
        notice = (
            f"🎲 New: {', '.join(new)}" if new else "Nobody else who entered can win."
        )
        await show(interaction, views.manage(info, notice))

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
    explain_error,
    group,
)

from ..core import store, views
from ..core.durations import DAY, parse_duration
from ..core.errors import GiveawayError
from ..core.i18n import tr, tr_problem
from ..core.options import (
    MAX_AMOUNT,
    MAX_ROLES,
    MAX_TICKETS,
    MAX_WINNERS,
    Options,
    Perk,
    is_emoji,
)
from ..core.runtime import Giveaways
from ..core.store import GiveawayInfo, Status
from . import forms
from .base import answered, respond_error, show, tell

if TYPE_CHECKING:
    from PikiBot.API import Bot

__all__ = ("PanelBundle",)

_P = rcrd.Permissions


def _number(text: str, maximum: int, minimum: int = 0) -> int:
    text = re.sub(r"[\s.,]", "", text)
    if not text.isdecimal() or not minimum <= int(text) <= maximum:
        raise GiveawayError(
            tr(
                "Write a whole number from {min} to {max}.",
                min=minimum,
                max=f"{maximum:,}",
            )
        )
    return int(text)


def _wait(join: str, duration: int, *, started: bool = False) -> int:
    """Seconds before the end when people can no longer enter, from how long they can."""
    join = join.strip()
    if not join:
        return 0
    if started and join == "0":
        return duration
    time = parse_duration(join)
    if time > duration:
        raise GiveawayError(
            tr("People cannot join for longer than the giveaway lasts.")
        )
    return duration - time


async def _allowed(member: rcrd.Member, permission: rcrd.Permissions) -> bool:
    """Whether someone has a permission in the server."""
    permissions = member.permissions
    if permissions is None:  # it is only sent with interactions
        permissions = await member.fetch_permissions()
    return bool(permissions & (permission | _P.ADMINISTRATOR))


def _prize(text: str) -> str:
    prize = " ".join(text.split())
    if not 0 < len(prize) <= 200:
        raise GiveawayError(tr("The prize needs between 1 and 200 characters."))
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
            raise GiveawayError(tr("Giveaways only work in servers."))
        if not Database.is_initialized():
            raise GiveawayError(
                tr("The database is not available yet. Try again in a few seconds.")
            )
        if not await _allowed(member, _P.MANAGE_GUILD):
            managers = (await store.settings(guild_id)).manager_roles
            user = source.author
            owner = user is not None and await self.bot.is_owner(user)
            if not owner and not managers & set(member.roles):
                raise GiveawayError(
                    tr(
                        "Only the giveaway managers can do this. You need the Manage Server permission, or a role chosen in the settings of `/giveaway panel`."
                    )
                )
        return guild_id, member

    async def _require_admin(self, interaction: rcrd.Interaction) -> int:
        """Check who can choose the managers, which are not the managers themselves."""
        guild_id, member = await self.require_manager(interaction)
        if not await _allowed(member, _P.MANAGE_GUILD):
            raise GiveawayError(
                tr("You need the Manage Server permission to change the settings.")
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
            raise GiveawayError(
                tr("You need the Manage Roles permission to give roles.")
            )
        cache = self.bot.cache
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
                raise GiveawayError(
                    tr("{role} cannot be given to anyone.", role=role.mention)
                )
            if role.permissions & ELEVATED_PERMISSIONS:
                raise GiveawayError(
                    tr(
                        "{role} can moderate the server, so it cannot be a prize.",
                        role=role.mention,
                    )
                )
            if role.position >= limit:
                raise GiveawayError(
                    tr("{role} is not below your highest role.", role=role.mention)
                )
            if role.position >= own:
                raise GiveawayError(
                    tr(
                        "I cannot give {role}. Drag my role above it in the settings of the server.",
                        role=role.mention,
                    )
                )

    # -- commands

    @rcrd.error_handler
    async def on_command_error(self, ctx: Any, error: Exception) -> None:
        if isinstance(error, (UsageError, GiveawayError)):
            await ctx.respond(
                components=views.card(
                    f"❌ {explain_error(error, ctx)}", views.ERROR_COLOR
                ),
                flags=views.COMPONENTS_V2,
                allowed_mentions=views.NO_PINGS,
                ephemeral=True,
            )
            return
        raise error

    @group(
        "giveaway",
        "Giveaways of this server",
        fallback="panel",
        aliases=("giveaways",),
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
            raise GiveawayError(tr("Choose a channel."))
        if not 1 <= winners <= MAX_WINNERS:
            raise GiveawayError(
                tr("There can be from 1 to {max} winners.", max=MAX_WINNERS)
            )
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
            raise GiveawayError(
                tr_problem(info.problem) if info.problem else tr("It could not start.")
            )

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
        await tell(interaction, self._started(info))

    def _started(self, info: GiveawayInfo) -> views.Parts:
        """What whoever starts a giveaway sees. If it could not start, it can be fixed."""
        if info.status == Status.DRAFT:
            return views.editor(info)
        channel = f"<#{info.channel_id}>"
        if info.status == Status.SCHEDULED:
            notice = tr(
                "🗓️ It will start {when} in {channel}.",
                when=views.when(info.starts_at),
                channel=channel,
            )
        else:
            notice = tr("🚀 The giveaway is in {channel}.", channel=channel)
        return views.manage(info, notice)

    @giveaway.command(name="create")
    async def create(self, ctx: Context) -> None:
        """Build a giveaway step by step: requirements, extra tickets, look and more."""
        if ctx.interaction is not None:
            await self.new_form(ctx.interaction, "build")

    @context_menu("Manage giveaway")
    async def manage_message(
        self, interaction: rcrd.Interaction, message: rcrd.Message
    ) -> None:
        guild_id, _ = await self.require_manager(interaction)
        giveaway_id = await store.find_by_message(message.id, guild_id)
        if giveaway_id is None:
            raise GiveawayError(tr("That message is not a giveaway."))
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
        await self._show_settings(interaction, guild_id, tr("✅ Saved."))

    @rcrd.component_listener("gw:blocked")
    @answered()
    async def set_blocked(
        self, interaction: rcrd.Interaction, select: rcrd.UserSelect
    ) -> None:
        guild_id, _ = await self.require_manager(interaction)
        await store.toggle_blocked(guild_id, map(int, interaction.values))
        await self._show_settings(interaction, guild_id, tr("✅ Saved."))

    @rcrd.component_listener("gw:reset:0")
    @answered()
    async def reset_defaults(self, interaction: rcrd.Interaction) -> None:
        guild_id, _ = await self.require_manager(interaction)
        await store.set_defaults(guild_id, None)
        await self._show_settings(
            interaction, guild_id, tr("✅ New giveaways will start from scratch.")
        )

    # -- creating

    @rcrd.component_listener("gw:new:{kind}")
    async def new_form(self, interaction: rcrd.Interaction, kind: str) -> None:
        try:
            await self.require_manager(interaction)
            title, fields = forms.new(kind == "quick")
            await interaction.send_modal(f"gw:create:{kind}", title, fields)
        except GiveawayError as error:
            await respond_error(interaction, error, deferred=False)

    @rcrd.modal_listener("gw:create:{kind}")
    @answered()
    async def on_create(
        self,
        interaction: rcrd.Interaction,
        kind: str,
        prize: str,
        duration: str,
        winners: str,
        join: str = "",
    ) -> None:
        amount = _number(winners, MAX_WINNERS, 1)
        if kind == "quick":
            info = await self._quick(interaction, duration, prize, amount)
            await show(interaction, self._started(info))
            return
        guild_id, member = await self.require_manager(interaction)
        if interaction.channel_id is None:
            raise GiveawayError(tr("Giveaways only work in servers."))
        lasts = parse_duration(duration)
        wait = _wait(join, lasts)
        giveaway_id = await store.create(
            guild_id=guild_id,
            channel_id=interaction.channel_id,
            host_id=member.id,
            prize=_prize(prize),
            duration=lasts,
            winners=amount,
        )
        if wait:
            await store.edit(giveaway_id, guild_id, options={"wait": wait})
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
        await show(interaction, self._started(info))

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
            views.editor(info, tr("📌 New giveaways will start with these settings.")),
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
            raise GiveawayError(tr("The channel cannot be changed after it starts."))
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
            winners=_number(winners, MAX_WINNERS, 1),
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
        join: str | None = None,
    ) -> None:
        guild_id, _ = await self.require_manager(interaction)
        info = await store.get(giveaway_id, guild_id)
        starts = parse_duration(starts_in) if starts_in.strip() else 0
        if info.status == Status.SCHEDULED and not starts:
            raise GiveawayError(
                tr("Write when it starts, or press **Start now** in its panel.")
            )
        lasts = parse_duration(duration)
        options = {"repeat": repeat}
        if join is not None or not info.options.drop:  # drops do not have the field
            started = info.status in (Status.RUNNING, Status.PAUSED)
            options["wait"] = _wait(join or "", lasts, started=started)
        await self._save(
            interaction,
            giveaway_id,
            options,
            time_left=lasts,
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
                tr(
                    "That is not an emoji. To use one of this server, write a backslash before it in a message and copy the result."
                )
            )
        if image and not re.fullmatch(r"https://[^\s.]+\.\S+", image):
            raise GiveawayError(
                tr("The image has to be a link that starts with `https://`.")
            )
        if ping is not None and not ping.mentionable:
            if not await _allowed(member, _P.MENTION_EVERYONE):
                raise GiveawayError(
                    tr(
                        "You do not have permission to mention {role}.",
                        role=ping.mention,
                    )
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

    # -- requirements

    async def _save_needs(
        self, interaction: rcrd.Interaction, giveaway_id: int, options: dict[str, Any]
    ) -> None:
        """Change the requirements, and show them again to go on adding."""
        guild_id, _ = await self.require_manager(interaction)
        await store.edit(giveaway_id, guild_id, options=options)
        self.giveaways.wake()
        info = await store.get(giveaway_id, guild_id)
        await show(interaction, views.requirements(info))

    @rcrd.component_listener("gw:needs:{giveaway_id}")
    @answered()
    async def needs(self, interaction: rcrd.Interaction, giveaway_id: int) -> None:
        guild_id, _ = await self.require_manager(interaction)
        info = await store.get(giveaway_id, guild_id)
        await show(interaction, views.requirements(info))

    @rcrd.component_listener("gw:need:{giveaway_id}")
    async def need(
        self,
        interaction: rcrd.Interaction,
        select: rcrd.StringSelect,
        giveaway_id: int,
    ) -> None:
        name = interaction.values[0]
        if name not in forms.NEEDS:
            await self._need_switch(interaction, giveaway_id, name)
            return
        try:
            guild_id, _ = await self.require_manager(interaction)
            info = await store.get(giveaway_id, guild_id)
            await interaction.send_modal(
                f"gw:need:{giveaway_id}:{name}",
                tr(views.REQUIREMENTS[name][1]),
                forms.NEEDS[name](info),
            )
        except GiveawayError as error:
            await respond_error(interaction, error, deferred=False)

    @answered()
    async def _need_switch(
        self, interaction: rcrd.Interaction, giveaway_id: int, name: str
    ) -> None:
        """Add a requirement that has nothing to choose."""
        if name in ("boosting", "tag"):
            await self._save_needs(interaction, giveaway_id, {name: True})

    @rcrd.component_listener("gw:unneed:{giveaway_id}:{name}")
    @answered()
    async def unneed(
        self, interaction: rcrd.Interaction, giveaway_id: int, name: str
    ) -> None:
        if name not in views.REQUIREMENTS:
            return
        options = {name: getattr(Options(), name)}
        if name == "messages":
            options["message_channels"] = []
        await self._save_needs(interaction, giveaway_id, options)

    @rcrd.component_listener("gw:match:{giveaway_id}:{match}")
    @answered()
    async def set_match(
        self, interaction: rcrd.Interaction, giveaway_id: int, match: str
    ) -> None:
        await self._save_needs(interaction, giveaway_id, {"match_any": match == "any"})

    async def _check_both(
        self,
        interaction: rcrd.Interaction,
        giveaway_id: int,
        roles: list[rcrd.Role],
        other: str,
    ) -> None:
        """Nobody could enter if a role was needed and forbidden."""
        guild_id, _ = await self.require_manager(interaction)
        options = (await store.get(giveaway_id, guild_id)).options
        both = [role.mention for role in roles if role.id in getattr(options, other)]
        if both:
            raise GiveawayError(
                tr(
                    "{roles} cannot be needed and forbidden at the same time.",
                    roles=", ".join(both),
                )
            )

    @rcrd.modal_listener("gw:need:{giveaway_id}:required_roles")
    @answered()
    async def on_required_roles(
        self,
        interaction: rcrd.Interaction,
        giveaway_id: int,
        roles: list[rcrd.Role],
        match: str = "any",
    ) -> None:
        await self._check_both(interaction, giveaway_id, roles, "blocked_roles")
        options = {
            "required_roles": [role.id for role in roles],
            "required_all": match == "all" and len(roles) > 1,
        }
        await self._save_needs(interaction, giveaway_id, options)

    @rcrd.modal_listener("gw:need:{giveaway_id}:blocked_roles")
    @answered()
    async def on_blocked_roles(
        self, interaction: rcrd.Interaction, giveaway_id: int, roles: list[rcrd.Role]
    ) -> None:
        await self._check_both(interaction, giveaway_id, roles, "required_roles")
        options = {"blocked_roles": [role.id for role in roles]}
        await self._save_needs(interaction, giveaway_id, options)

    @rcrd.modal_listener("gw:form:{giveaway_id}:bypass")
    @answered()
    async def on_bypass(
        self, interaction: rcrd.Interaction, giveaway_id: int, roles: list[rcrd.Role]
    ) -> None:
        options = {"bypass_roles": [role.id for role in roles]}
        await self._save_needs(interaction, giveaway_id, options)

    @rcrd.modal_listener("gw:need:{giveaway_id}:messages")
    @answered()
    async def on_messages(
        self,
        interaction: rcrd.Interaction,
        giveaway_id: int,
        amount: str,
        channels: list[rcrd.Channel],
    ) -> None:
        options = {
            "messages": _number(amount, MAX_AMOUNT, 1),
            "message_channels": [channel.id for channel in channels],
        }
        await self._save_needs(interaction, giveaway_id, options)

    @rcrd.modal_listener("gw:need:{giveaway_id}:voice")
    @answered()
    async def on_voice(
        self, interaction: rcrd.Interaction, giveaway_id: int, amount: str
    ) -> None:
        options = {"voice": _number(amount, MAX_AMOUNT, 1)}
        await self._save_needs(interaction, giveaway_id, options)

    @rcrd.modal_listener("gw:need:{giveaway_id}:{name}")
    @answered()
    async def on_days(
        self, interaction: rcrd.Interaction, giveaway_id: int, name: str, amount: str
    ) -> None:
        if name in ("member_days", "account_days", "win_days"):
            options = {name: _number(amount, 3650, 1)}
            await self._save_needs(interaction, giveaway_id, options)

    # -- the rest of the forms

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
        amount = _number(tickets, MAX_TICKETS)
        extra = parse_duration(claim, maximum=30 * DAY) if claim.strip() else 0
        chosen = {role.id for role in roles}
        perks = [perk for perk in info.options.perks if perk.role not in chosen]
        if amount or extra:
            perks += [Perk(role.id, amount, extra) for role in roles]
        if len(perks) > MAX_ROLES:
            raise GiveawayError(
                tr(
                    "There can be at most {max} roles with extra tickets.",
                    max=MAX_ROLES,
                )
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
                raise GiveawayError(tr("Nobody won this giveaway."))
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
                notice = tr("🏁 The giveaway has ended.")
            case "cancel!":
                await store.cancel(giveaway_id, guild_id)
                notice = tr("🚫 The giveaway was cancelled.")
            case "pause":
                await store.pause(giveaway_id, guild_id)
                notice = tr(
                    "⏸️ Nobody can enter until you resume it, and the time does not pass."
                )
            case "resume":
                await store.resume(giveaway_id, guild_id)
                notice = tr("▶️ The giveaway goes on.")
            case "start":
                info = await self._start(giveaway_id, guild_id, now=True)
                if info.status == Status.DRAFT:
                    await show(interaction, views.editor(info))
                    return
                notice = tr(
                    "🚀 The giveaway is in {channel}.", channel=f"<#{info.channel_id}>"
                )
            case "copy":
                copied = await store.copy(giveaway_id, guild_id, member.id)
                await show(interaction, views.editor(await store.get(copied, guild_id)))
                return
            case "delete!":
                await store.remove(giveaway_id, guild_id)
                found = await store.list_guild(guild_id)
                await show(
                    interaction, views.hub(found, 0, tr("🗑️ The giveaway was deleted."))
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
            tr("🎲 New: {names}", names=", ".join(new))
            if new
            else tr("Nobody else who entered can win.")
        )
        await show(interaction, views.manage(info, notice))

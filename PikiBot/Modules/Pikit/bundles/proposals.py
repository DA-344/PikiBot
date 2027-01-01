"""
PikiBot Noncommercial License 1.1.0

(c) Copyright 2026-present, DA-344
"""

from __future__ import annotations

import logging
from collections.abc import Coroutine
from typing import Any

import rcrd

from PikiBot.API import Bot, Database, PikiBundle, PikiGroup

from ..core import store, views
from ..core.errors import PikitError
from ..core.i18n import tr
from ..core.runtime import Pikit

__all__ = ("ProposalBundle",)

_log = logging.getLogger(__name__)

_MANAGE_GUILD = rcrd.Permissions.MANAGE_GUILD


async def _guild(interaction: rcrd.Interaction) -> int:
    member = interaction.member
    if interaction.guild_id is None or member is None:
        raise PikitError("not_member")
    permissions = member.permissions
    if permissions is None:
        permissions = await member.fetch_permissions()
    if not permissions & (_MANAGE_GUILD | rcrd.Permissions.ADMINISTRATOR):
        raise PikitError("no_permission")
    if not Database.is_initialized():
        raise PikitError("failed")
    return interaction.guild_id


class ProposalBundle(
    PikiBundle,
    name="Pikit",
    default_member_permissions=_MANAGE_GUILD,
    contexts=[rcrd.InteractionContextType.GUILD],
):
    """See the changes proposed for the server."""

    pikit = PikiGroup("pikit", "Changes proposed for this server")

    def __init__(self, bot: Bot, engine: Pikit) -> None:
        self._dashboard_url = bot.dashboard_url
        self.engine = engine

    @rcrd.error_handler
    async def on_command_error(
        self, interaction: rcrd.Interaction, error: Exception
    ) -> None:
        if isinstance(error, PikitError):
            await self._reply(interaction, views.error(error.code))
            return
        raise error

    async def _reply(self, interaction: rcrd.Interaction, parts: views.Parts) -> None:
        await interaction.respond(
            components=parts,
            flags=views.COMPONENTS_V2,
            allowed_mentions=views.NO_PINGS,
            ephemeral=True,
        )

    def _url(self, guild_id: int, path: str = "") -> str | None:
        base = self._dashboard_url
        return base and f"{base}/servers/{guild_id}/pikit{path}"

    @pikit.command("list")
    async def list_proposals(self, interaction: rcrd.Interaction) -> None:
        """See the open proposals of this server."""
        guild_id = await _guild(interaction)
        found = await store.open_proposals(guild_id)
        await self._reply(interaction, views.proposals(found, self._url(guild_id)))

    @pikit.command("show")
    async def show(self, interaction: rcrd.Interaction, number: int) -> None:
        """See what a proposal changes.

        Parameters
        ----------
        number:
            The number of the proposal.
        """
        guild_id = await _guild(interaction)
        if not 0 < number < 2**31:
            raise PikitError("missing")
        found = await store.by_number(guild_id, number)
        url = self._url(guild_id, f"/{number}")
        await self._reply(interaction, views.proposal(found, url))

    @pikit.command("history")
    async def history(self, interaction: rcrd.Interaction) -> None:
        """See the last changes made with Pikit."""
        guild_id = await _guild(interaction)
        found = await store.history(guild_id, views.MAX_SHOWN)
        url = self._url(guild_id, "?show=history")
        await self._reply(interaction, views.history(found, url))

    # -- the buttons of the messages

    async def _act(
        self,
        interaction: rcrd.Interaction,
        kind: str,
        proposal_id: int,
        edit: int,
        text: str,
        data: dict[str, str] | None = None,
    ) -> None:
        """Do something with a proposal. Whether they can do it is checked by the engine."""
        await interaction.defer(ephemeral=True)
        member = interaction.member
        if interaction.guild_id is None or member is None:
            raise PikitError("not_member")
        if not Database.is_initialized():
            raise PikitError("failed")
        # The proposal is only looked for in this server, and only with the changes that they saw.
        await self.engine.act(
            kind, interaction.guild_id, proposal_id, member.id, edit, data
        )
        await self._reply(interaction, views.done(text))

    @rcrd.component_listener("pk:approve:{proposal_id}:{edit}")
    async def approve(
        self, interaction: rcrd.Interaction, proposal_id: int, edit: int
    ) -> None:
        await self._safely(
            interaction,
            self._act(interaction, "approve", proposal_id, edit, tr("Approved.")),
        )

    @rcrd.component_listener("pk:apply:{proposal_id}:{edit}")
    async def apply(
        self, interaction: rcrd.Interaction, proposal_id: int, edit: int
    ) -> None:
        await self._safely(
            interaction,
            self._act(interaction, "apply", proposal_id, edit, tr("Applying it now.")),
        )

    @rcrd.component_listener("pk:changes:{proposal_id}:{edit}")
    async def changes(
        self, interaction: rcrd.Interaction, proposal_id: int, edit: int
    ) -> None:
        text = rcrd.TextInput(
            "text",
            style=rcrd.TextInputStyle.PARAGRAPH,
            required=True,
            max_length=2000,
        )
        await interaction.send_modal(
            f"pk:changes:{proposal_id}:{edit}",
            tr("Ask for changes"),
            [rcrd.Label(tr("What has to change?"), text)],
        )

    @rcrd.modal_listener("pk:changes:{proposal_id}:{edit}")
    async def on_changes(
        self, interaction: rcrd.Interaction, proposal_id: int, edit: int
    ) -> None:
        data = {"text": str(interaction.modal_values.get("text") or "")}
        await self._safely(
            interaction,
            self._act(interaction, "changes", proposal_id, edit, tr("Sent."), data),
        )

    async def _safely(
        self, interaction: rcrd.Interaction, work: Coroutine[Any, Any, None]
    ) -> None:
        try:
            await work
        except PikitError as error:
            await self._reply(interaction, views.error(error.code))
        except Exception:
            _log.exception("A button of a proposal failed")
            await self._reply(interaction, views.error("failed"))

    # -- what people change in Discord

    @rcrd.listen("GUILD_CREATE")
    async def on_guild_create(self, event: rcrd.GuildCreate) -> None:
        self.engine.outside.connected(event.guild.id)

    @rcrd.listen("GUILD_DELETE")
    async def on_guild_delete(self, guild: rcrd.UnavailableGuild) -> None:
        self.engine.outside.left(guild.id)

    @rcrd.listen("CHANNEL_CREATE")
    async def on_channel_create(self, channel: rcrd.Channel) -> None:
        self._changed(channel.guild_id)

    @rcrd.listen("CHANNEL_UPDATE")
    async def on_channel_update(self, channel: rcrd.Channel) -> None:
        self._changed(channel.guild_id)

    @rcrd.listen("CHANNEL_DELETE")
    async def on_channel_delete(self, channel: rcrd.Channel) -> None:
        self._changed(channel.guild_id)

    @rcrd.listen("GUILD_ROLE_CREATE")
    async def on_role_create(self, event: rcrd.GuildRole) -> None:
        self._changed(event.guild_id)

    @rcrd.listen("GUILD_ROLE_UPDATE")
    async def on_role_update(self, event: rcrd.GuildRole) -> None:
        self._changed(event.guild_id)

    @rcrd.listen("GUILD_ROLE_DELETE")
    async def on_role_delete(self, event: rcrd.GuildRoleDelete) -> None:
        self._changed(event.guild_id)

    @rcrd.listen("GUILD_UPDATE")
    async def on_guild_update(self, guild: rcrd.Guild) -> None:
        self._changed(guild.id)

    @rcrd.listen("AUTO_MODERATION_RULE_CREATE")
    async def on_rule_create(self, rule: rcrd.AutoModerationRule) -> None:
        self.engine.outside.touched(rule.guild_id, deep=True)

    @rcrd.listen("AUTO_MODERATION_RULE_UPDATE")
    async def on_rule_update(self, rule: rcrd.AutoModerationRule) -> None:
        self.engine.outside.touched(rule.guild_id, deep=True)

    @rcrd.listen("AUTO_MODERATION_RULE_DELETE")
    async def on_rule_delete(self, rule: rcrd.AutoModerationRule) -> None:
        self.engine.outside.touched(rule.guild_id, deep=True)

    @rcrd.listen("GUILD_AUDIT_LOG_ENTRY_CREATE")
    async def on_audit_log_entry(self, entry: rcrd.AuditLogEntry) -> None:
        self.engine.outside.entry(entry)

    def _changed(self, guild_id: int | None) -> None:
        if guild_id is not None:
            self.engine.outside.touched(guild_id)

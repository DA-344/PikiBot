"""
PikiBot Noncommercial License 1.1.0

(c) Copyright 2026-present, DA-344
"""

from __future__ import annotations

from typing import Any

import msgspec
import rcrd

from PikiBot.API import Context, duet

from ..core import views
from ..core.errors import Problem
from ..core.i18n import tr
from ..core.options import Artwork
from ..core.views import COMPONENTS_V2, NO_PINGS
from .base import MusicBundle, answered, tell

__all__ = ("SettingsBundle",)


class SettingsBundle(
    MusicBundle, name="Music settings", contexts=[rcrd.InteractionContextType.GUILD]
):
    """Choose who controls the music and how the player looks."""

    async def _require_dj(self, source: Context | rcrd.Interaction) -> tuple[int, bool]:
        """Check who can change the settings. Returns whether they can also choose the DJs."""
        guild_id, member = source.guild_id, source.member
        if guild_id is None or member is None:
            raise Problem(tr("Music only works in servers."))
        if await self.polls.is_admin(member):
            return guild_id, True
        if not await self.polls.is_dj(guild_id, member):
            raise Problem(
                tr(
                    "Only the DJs can change the settings. You need the Manage Server permission, or one of the DJ roles."
                )
            )
        return guild_id, False

    @duet(name="settings")
    async def settings(self, ctx: Context) -> None:
        """Choose the DJs, the votes and how the player looks."""
        guild_id, admin = await self._require_dj(ctx)
        await ctx.respond(
            components=views.settings(await self.polls.settings.get(guild_id), admin=admin),
            flags=COMPONENTS_V2,
            allowed_mentions=NO_PINGS,
            ephemeral=True,
        )

    async def _save(self, interaction: rcrd.Interaction, **changes: Any) -> None:
        guild_id, admin = await self._require_dj(interaction)
        options = await self.polls.settings.save(guild_id, **changes)
        player = self.music.client.player_manager.get(guild_id)
        if player is not None:
            self.panels.refresh(player)
        await interaction.edit_original_response(
            components=views.settings(options, admin=admin),
            flags=COMPONENTS_V2,
            allowed_mentions=NO_PINGS,
        )

    @rcrd.component_listener("mu:settings")
    @answered
    async def open(self, interaction: rcrd.Interaction) -> None:
        guild_id, admin = await self._require_dj(interaction)
        options = await self.polls.settings.get(guild_id)
        await tell(interaction, views.settings(options, admin=admin))

    @rcrd.component_listener("mu:dj")
    @answered
    async def set_djs(self, interaction: rcrd.Interaction, select: rcrd.RoleSelect) -> None:
        guild_id, admin = await self._require_dj(interaction)
        if not admin:
            raise Problem(tr("You need the Manage Server permission to choose the DJ roles."))
        # Everyone has the role with the ID of the server.
        roles = {int(value) for value in interaction.values} - {guild_id}
        await self._save(interaction, dj_roles=sorted(roles))

    @rcrd.component_listener("mu:set:{name}")
    @answered
    async def change(
        self, interaction: rcrd.Interaction, select: rcrd.StringSelect, name: str
    ) -> None:
        guild_id, _ = await self._require_dj(interaction)
        values = interaction.values
        panel = (await self.polls.settings.get(guild_id)).panel
        match name:
            case "skip":
                await self._save(interaction, skip_votes=values[0])
            case "previous":
                await self._save(interaction, previous_votes=values[0])
            case "shows":
                shown = {option: option in values for option in views.SHOWS}
                await self._save(interaction, panel=msgspec.structs.replace(panel, **shown))
            case "artwork":
                panel = msgspec.structs.replace(panel, artwork=Artwork(values[0]))
                await self._save(interaction, panel=panel)
            case "color":
                color = None if values[0] == "source" else int(values[0])
                await self._save(interaction, panel=msgspec.structs.replace(panel, color=color))

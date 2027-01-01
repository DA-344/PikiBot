"""
PikiBot Noncommercial License 1.1.0

(c) Copyright 2026-present, DA-344
"""

from __future__ import annotations

from typing import Any

import rcrd

from ..core import views
from ..core.errors import NOTHING, Problem
from ..core.i18n import tr
from ..core.polls import Action
from ..core.service import VOLUME_STEP, is_link
from ..core.views import COMPONENTS_V2, NO_PINGS, Parts
from ..wrapper import Player
from .base import MusicBundle, answered, tell

__all__ = ("PanelBundle",)


class PanelBundle(MusicBundle, name="Music panel"):
    """The buttons of the player and of the queue."""

    async def _control(self, interaction: rcrd.Interaction) -> Player:
        if self.music.client.player_manager.get(interaction.guild_id or 0) is None:
            # It is an old panel, so it should not look like it works.
            await interaction.edit_original_response(
                components=views.ended(), flags=COMPONENTS_V2, allowed_mentions=NO_PINGS
            )
            raise Problem(tr(NOTHING))
        return await self.control(interaction)

    async def _run_or_vote(
        self, interaction: rcrd.Interaction, player: Player, action: Action
    ) -> None:
        member = interaction.member
        assert member is not None
        if not await self.polls.needs_vote(player, member, action):
            await action.run()
            # Stopping closes the player, which already changes the panel.
            if self.music.client.player_manager.get(player.guild_id) is player:
                await self.panels.respond(interaction, player)
            return

        async def send(parts: Parts) -> Any:
            return await interaction.followup(
                components=parts, flags=COMPONENTS_V2, allowed_mentions=NO_PINGS
            )

        if not await self.polls.ask(player, member, action, send):
            await tell(interaction, views.card(tr("🗳️ You voted yes.")))

    @rcrd.component_listener("mu:vote:{poll_id}:{answer}")
    @answered
    async def vote(self, interaction: rcrd.Interaction, poll_id: str, answer: str) -> None:
        author = interaction.author
        assert author is not None
        poll = await self.polls.vote(poll_id, author.id, answer == "yes")
        await interaction.edit_original_response(
            components=views.poll(poll), flags=COMPONENTS_V2, allowed_mentions=NO_PINGS
        )
        self.panels.refresh(poll.player)

    # ---- player -----------------------------------------------------------------------------

    @rcrd.component_listener("mu:pause")
    @answered
    async def pause(self, interaction: rcrd.Interaction) -> None:
        player = await self._control(interaction)
        await self.music.pause(player)
        await self.panels.respond(interaction, player)

    @rcrd.component_listener("mu:skip")
    @answered
    async def skip(self, interaction: rcrd.Interaction) -> None:
        player = await self._control(interaction)
        await self._run_or_vote(interaction, player, self.music.skip_action(player))

    @rcrd.component_listener("mu:previous")
    @answered
    async def previous(self, interaction: rcrd.Interaction) -> None:
        player = await self._control(interaction)
        await self._run_or_vote(interaction, player, self.music.previous_action(player))

    @rcrd.component_listener("mu:shuffle")
    @answered
    async def shuffle(self, interaction: rcrd.Interaction) -> None:
        player = await self._control(interaction)
        self.music.toggle_shuffle(player)
        await self.panels.respond(interaction, player)

    @rcrd.component_listener("mu:loop")
    @answered
    async def loop(self, interaction: rcrd.Interaction) -> None:
        player = await self._control(interaction)
        self.music.set_loop(player)
        await self.panels.respond(interaction, player)

    @rcrd.component_listener("mu:quieter")
    @answered
    async def quieter(self, interaction: rcrd.Interaction) -> None:
        await self._change_volume(interaction, -VOLUME_STEP)

    @rcrd.component_listener("mu:louder")
    @answered
    async def louder(self, interaction: rcrd.Interaction) -> None:
        await self._change_volume(interaction, VOLUME_STEP)

    async def _change_volume(self, interaction: rcrd.Interaction, change: int) -> None:
        player = await self._control(interaction)
        await self.music.set_volume(player, player.volume + change)
        await self.panels.respond(interaction, player)

    @rcrd.component_listener("mu:stop")
    @answered
    async def stop(self, interaction: rcrd.Interaction) -> None:
        player = await self._control(interaction)
        message = interaction.message
        if message is not None:
            player.panel = (message.channel_id, message.id)
        await self._run_or_vote(interaction, player, self.music.stop_action(player))

    @rcrd.component_listener("mu:jump")
    @answered
    async def jump(self, interaction: rcrd.Interaction, select: rcrd.StringSelect) -> None:
        player = await self._control(interaction)
        index = self._chosen(player, interaction)
        await self._run_or_vote(interaction, player, self.music.jump_action(player, index))

    def _chosen(self, player: Player, interaction: rcrd.Interaction) -> int:
        number, _, identifier = interaction.values[0].partition(":")
        return self.music.find_index(player, int(number), identifier)

    @rcrd.component_listener("mu:add")
    async def add(self, interaction: rcrd.Interaction) -> None:
        # Forms have to be the first answer, so this cannot defer.
        await interaction.send_modal(
            "mu:add",
            tr("Add a song"),
            [
                rcrd.Label(
                    tr("What do you want to listen to?"),
                    rcrd.TextInput("song", max_length=500),
                    description=tr("The name of a song, or a link to a song or a playlist"),
                )
            ],
        )

    @rcrd.modal_listener("mu:add")
    @answered
    async def on_add(self, interaction: rcrd.Interaction, song: str) -> None:
        author = interaction.author
        assert author is not None
        if not is_link(song):
            await self.music.channel_of(interaction.guild_id, author.id)
            tracks = await self.music.find(song, views.CHOICES)
            await tell(interaction, views.choices(tracks, author.id, "panel"))
            return
        result = await self.music.play(interaction.guild_id, author.id, song)
        await self.panels.respond(interaction, self.music.get(interaction.guild_id))
        await tell(interaction, views.added(result))

    @rcrd.component_listener("mu:pick:{user_id}:{origin}")
    @answered
    async def pick(
        self, interaction: rcrd.Interaction, select: rcrd.StringSelect, user_id: int, origin: str
    ) -> None:
        """Add the song that was chosen in the results of a search."""
        author, message = interaction.author, interaction.message
        assert author is not None
        if author.id != user_id:
            # With a prefix, the results cannot be private.
            raise Problem(tr("Only who searched can choose. Search with `/music play`."))
        result = await self.music.play(interaction.guild_id, author.id, interaction.values[0])
        player = self.music.get(interaction.guild_id)
        parts = views.added(result)
        if player.panel is None:
            sent = await interaction.followup(
                components=await self.panels.build(player),
                flags=COMPONENTS_V2,
                allowed_mentions=NO_PINGS,
            )
            await self.panels.attach(player, sent)
        else:
            self.panels.refresh(player)
            private = message is not None and message.flags & rcrd.MessageFlags.EPHEMERAL
            if origin == "play" and private:
                # Like with a link, the others see what was added.
                await interaction.followup(
                    components=parts, flags=COMPONENTS_V2, allowed_mentions=NO_PINGS
                )
                await interaction.delete_original_response()
                return
        await interaction.edit_original_response(
            components=parts, flags=COMPONENTS_V2, allowed_mentions=NO_PINGS
        )

    # ---- queue ------------------------------------------------------------------------------

    @rcrd.component_listener("mu:queue:{page}")
    @answered
    async def show_queue(self, interaction: rcrd.Interaction, page: int) -> None:
        # Anyone can look at it, also from outside of the channel.
        player = self.music.get(interaction.guild_id)
        await self._show(interaction, views.queue_page(player, page))

    @staticmethod
    async def _show(interaction: rcrd.Interaction, parts: Parts) -> None:
        """Show the queue in its own message, or in a new one from the panel."""
        message = interaction.message
        if message is not None and message.flags & rcrd.MessageFlags.EPHEMERAL:
            await interaction.edit_original_response(
                components=parts, flags=COMPONENTS_V2, allowed_mentions=NO_PINGS
            )
        else:
            await tell(interaction, parts)

    @rcrd.component_listener("mu:list:{action}:{page}")
    @answered
    async def change_queue(self, interaction: rcrd.Interaction, action: str, page: int) -> None:
        player = await self.control(interaction)
        match action:
            case "shuffle":
                self.music.toggle_shuffle(player)
            case "loop":
                self.music.set_loop(player)
            case "autoplay":
                self.music.toggle_autoplay(player)
            case "clear":
                player.queue.clear()
        self.panels.refresh(player)
        await self._show(interaction, views.queue_page(player, page))

    @rcrd.component_listener("mu:remove:{page}")
    @answered
    async def remove(
        self, interaction: rcrd.Interaction, select: rcrd.StringSelect, page: int
    ) -> None:
        player = await self.control(interaction)
        track = player.queue.remove_at(self._chosen(player, interaction))
        self.panels.refresh(player)
        notice = tr("🗑️ Removed {song}.", song=views.link(track))
        await self._show(interaction, views.queue_page(player, page, notice))

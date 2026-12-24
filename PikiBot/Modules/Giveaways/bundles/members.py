"""
PikiBot Noncommercial License 1.1.0

(c) Copyright 2026-present, DA-344
"""

from __future__ import annotations

import rcrd

from PikiBot.API import Database, PikiBundle

from ..core import store, views
from ..core.errors import GiveawayError
from ..core.runtime import Giveaways
from ..core.views import PEOPLE_SIZE
from .base import answered, show, tell

__all__ = ("MemberBundle",)


def _place(interaction: rcrd.Interaction) -> tuple[int, rcrd.Member]:
    if interaction.guild_id is None or interaction.member is None:
        raise GiveawayError("Giveaways only work in servers.")
    return interaction.guild_id, interaction.member


class MemberBundle(PikiBundle, name="Giveaways for members"):
    """What everybody can do: enter, leave, claim a prize and see who entered."""

    def __init__(self, giveaways: Giveaways) -> None:
        self.giveaways = giveaways

    @rcrd.component_listener("gw:enter:{giveaway_id}")
    @answered(new=True)
    async def enter(self, interaction: rcrd.Interaction, giveaway_id: int) -> None:
        guild_id, member = _place(interaction)
        await tell(
            interaction, await self.giveaways.enter(giveaway_id, guild_id, member)
        )

    @rcrd.component_listener("gw:leave:{giveaway_id}")
    @answered()
    async def leave(self, interaction: rcrd.Interaction, giveaway_id: int) -> None:
        guild_id, member = _place(interaction)
        info = await store.get(giveaway_id, guild_id)
        left = await store.leave(giveaway_id, member.id)
        if left:
            self.giveaways.recount(giveaway_id)
        await show(
            interaction,
            [
                *views.card("🚪 You left the giveaway.", info.options.color),
                rcrd.ActionRow(
                    [
                        views.button(
                            "enter", giveaway_id, "Enter again", info.options.emoji
                        )
                    ]
                ),
            ],
        )

    @rcrd.component_listener("gw:claim:{giveaway_id}")
    @answered(new=True)
    async def claim(self, interaction: rcrd.Interaction, giveaway_id: int) -> None:
        guild_id, member = _place(interaction)
        text = await self.giveaways.claim(giveaway_id, guild_id, member.id)
        await tell(interaction, views.card(text, views.OK_COLOR))

    @rcrd.component_listener("gw:people:{giveaway_id}:{page}")
    @answered()
    async def people(
        self, interaction: rcrd.Interaction, giveaway_id: int, page: int
    ) -> None:
        guild_id, _ = _place(interaction)
        info = await store.get(giveaway_id, guild_id)
        rows = await store.entries_page(giveaway_id, max(page, 0), PEOPLE_SIZE)
        await show(interaction, views.people(info, rows, max(page, 0)))

    # -- events

    @rcrd.listen("MESSAGE_CREATE")
    async def on_message(self, message: rcrd.Message) -> None:
        author = message.author
        if (
            message.guild_id is not None
            and author is not None
            and not author.bot
            and message.webhook_id is None
        ):
            self.giveaways.count_message(message.guild_id, author.id)

    @rcrd.listen("MESSAGE_DELETE")
    async def on_message_delete(self, message: rcrd.MessageDelete) -> None:
        if message.guild_id is not None and Database.is_initialized():
            await self.giveaways.message_deleted(message.id, message.guild_id)

    @rcrd.listen("GUILD_MEMBER_REMOVE")
    async def on_member_remove(self, event: rcrd.GuildUser) -> None:
        if Database.is_initialized():
            await self.giveaways.member_left(event.guild_id, event.user.id)

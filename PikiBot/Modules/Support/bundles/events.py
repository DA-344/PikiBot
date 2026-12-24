"""
PikiBot Noncommercial License 1.1.0

(c) Copyright 2026-present, DA-344
"""

from __future__ import annotations

import rcrd

from PikiBot.API import Database, PikiBundle, ignores_switch

from ..core.runtime import SupportDesk

__all__ = ("EventBundle",)


class EventBundle(PikiBundle, name="Support events"):
    """Tells the support desk what happens in Discord."""

    def __init__(self, desk: SupportDesk) -> None:
        self.desk = desk

    @rcrd.listen("MESSAGE_CREATE")
    async def on_message(self, message: rcrd.Message) -> None:
        if self.desk.follows(message.channel_id):
            await self.desk.message_sent(message)

    @rcrd.listen("MESSAGE_UPDATE")
    async def on_message_edit(self, message: rcrd.Message) -> None:
        if self.desk.follows(message.channel_id):
            await self.desk.message_edited(message)

    @rcrd.listen("MESSAGE_DELETE")
    async def on_message_delete(self, message: rcrd.MessageDelete) -> None:
        await self.desk.messages_deleted(message.channel_id, [message.id])

    @rcrd.listen("MESSAGE_DELETE_BULK")
    async def on_bulk_delete(self, messages: rcrd.MessageDeleteBulk) -> None:
        await self.desk.messages_deleted(messages.channel_id, messages.ids)

    @rcrd.listen("THREAD_DELETE")
    async def on_thread_delete(self, thread: rcrd.ThreadDelete) -> None:
        if Database.is_initialized():
            await self.desk.thread_deleted(thread.id)

    @rcrd.listen("CHANNEL_DELETE")
    async def on_channel_delete(self, channel: rcrd.Channel) -> None:
        if Database.is_initialized():
            await self.desk.channel_deleted(channel.id, channel.guild_id)

    # Every server sends it when the bot starts, and most of them do not use the module.
    @rcrd.listen("GUILD_CREATE")
    @ignores_switch
    async def on_guild(self, event: rcrd.GuildCreate) -> None:
        if Database.is_initialized():
            await self.desk.guild_available(event.guild.id, event.threads)

    @rcrd.listen("GUILD_MEMBER_UPDATE")
    async def on_member_update(self, member: rcrd.Member) -> None:
        if member.guild_id is not None and Database.is_initialized():
            await self.desk.member_changed(member.guild_id, member)

    @rcrd.listen("GUILD_MEMBER_REMOVE")
    async def on_member_remove(self, event: rcrd.GuildUser) -> None:
        if Database.is_initialized():
            await self.desk.member_left(event.guild_id, event.user.id)

    @rcrd.listen("GUILD_ROLE_DELETE")
    async def on_role_delete(self, event: rcrd.GuildRoleDelete) -> None:
        self.desk.role_deleted(event.guild_id, event.role_id)

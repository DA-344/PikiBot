"""
PikiBot Noncommercial License 1.1.0

(c) Copyright 2026-present, DA-344
"""

# The messages about the proposals, in the channel that each server chose.
from __future__ import annotations

import logging
from typing import TYPE_CHECKING, Any

import rcrd

from . import views

if TYPE_CHECKING:
    from PikiBot.API import Bot

    from .store import NoticeInfo

__all__ = ("send",)

_log = logging.getLogger(__name__)


def _message(http: Any, channel_id: int, message_id: int) -> rcrd.Message:
    """Build a message that can be edited without having to fetch it."""
    return rcrd.Message.from_dict(
        {
            "id": str(message_id),
            "channel_id": str(channel_id),
            "author": {"id": "0", "username": "", "discriminator": "0", "avatar": None},
            "content": "",
            "timestamp": "2026-01-01T00:00:00+00:00",
            "edited_timestamp": None,
            "tts": False,
            "mention_everyone": False,
            "mentions": [],
            "mention_roles": [],
            "attachments": [],
            "embeds": [],
            "pinned": False,
            "type": 0,
        },
        http,
    )


async def send(bot: Bot, notice: NoticeInfo, parts: views.Parts) -> int | None:
    """Send the message of a proposal, or edit it. Returns its ID, if there still is one."""
    try:
        if notice.message_id is not None:
            message = _message(bot.http, notice.channel_id, notice.message_id)
            await message.edit(components=parts, allowed_mentions=views.NO_PINGS)
            return notice.message_id
        channel = await bot.http.fetch_channel(notice.channel_id)
        # The dashboard chooses the channel, so it could be from another server.
        if channel.guild_id != notice.guild_id or not isinstance(
            channel, rcrd.Messageable
        ):
            return None
        sent = await channel.send(
            components=parts, flags=views.COMPONENTS_V2, allowed_mentions=views.NO_PINGS
        )
        return sent.id
    except rcrd.HTTPException as error:
        if error.status is None or error.status == 429 or error.status >= 500:
            raise
        _log.info("Could not write in channel %s: %r", notice.channel_id, error)
        return None

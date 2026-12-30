"""
PikiBot Noncommercial License 1.1.0

(c) Copyright 2026-present, DA-344
"""

from __future__ import annotations

from typing import Any

import rcrd

from .views import COMPONENTS_V2, NO_PINGS, Parts


def partial(http: Any, channel_id: int, message_id: int) -> rcrd.Message:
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


async def edit(http: Any, place: tuple[int, int], parts: Parts) -> None:
    """Replace the content of a message, given the IDs of its channel and of itself."""
    await partial(http, *place).edit(
        components=parts, flags=COMPONENTS_V2, allowed_mentions=NO_PINGS
    )

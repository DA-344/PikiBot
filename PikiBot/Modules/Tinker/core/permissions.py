"""
PikiBot Noncommercial License 1.1.0

(c) Copyright 2026-present, DA-344
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from typing import TYPE_CHECKING

from rcrd import Permissions

if TYPE_CHECKING:
    import rcrd

__all__ = ("trace_permissions",)


def trace_permissions(
    *,
    guild_id: int,
    owner_id: int,
    member_id: int,
    member_roles: Iterable[int],
    roles: Mapping[int, rcrd.Role],
    overwrites: Iterable[rcrd.PermissionOverwrite],
) -> dict[Permissions, tuple[bool, str]]:
    """Calculate the permissions of a member in a channel like Discord does, with their reasons."""
    if member_id == owner_id:
        return dict.fromkeys(Permissions, (True, "owns the server"))

    result = dict.fromkeys(Permissions, (False, "no role allows it"))

    def apply(value: int, allowed: bool, reason: str) -> None:
        for permission in Permissions:
            if value & permission and result[permission][0] is not allowed:
                result[permission] = (allowed, reason)

    # The ID of the @everyone role is the one of the server.
    own = [roles[i] for i in (guild_id, *member_roles) if i in roles]
    for role in own:
        apply(role.permissions, True, f"role {role.name}")
    for role in own:
        if role.permissions & Permissions.ADMINISTRATOR:
            everything = sum(Permissions)
            apply(everything, True, f"administrator, from role {role.name}")
            return result

    channel = {overwrite.id: overwrite for overwrite in overwrites}
    if everyone := channel.get(guild_id):
        apply(everyone.deny, False, "channel, for @everyone")
        apply(everyone.allow, True, "channel, for @everyone")
    specific = [(role, channel[role.id]) for role in own[1:] if role.id in channel]
    # A role that allows a permission wins over another one that denies it.
    for role, overwrite in specific:
        apply(overwrite.deny, False, f"channel, for role {role.name}")
    for role, overwrite in specific:
        apply(overwrite.allow, True, f"channel, for role {role.name}")
    if member := channel.get(member_id):
        apply(member.deny, False, "channel, for this member")
        apply(member.allow, True, "channel, for this member")
    return result

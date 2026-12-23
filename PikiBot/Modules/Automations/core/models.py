"""
PikiBot Noncommercial License 1.1.0

(c) Copyright 2026-present, DA-344
"""

from __future__ import annotations

from uuid import UUID, uuid4

from sqlalchemy import (
    BigInteger,
    Boolean,
    ForeignKey,
    String,
    Text,
    UniqueConstraint,
    Uuid,
)
from sqlalchemy.dialects.postgresql import ARRAY
from sqlalchemy.orm import Mapped, mapped_column

from PikiBot.API import database_model


@database_model(table_name="automations_guild_config")
class GuildAutomationConfig:
    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=False)
    ignored_channels: Mapped[list[int]] = mapped_column(
        ARRAY(BigInteger), default=list, nullable=False
    )


@database_model(table_name="automations_guild_list")
class GuildAutomations:
    id: Mapped[UUID] = mapped_column(Uuid, primary_key=True, default=uuid4)
    guild_id: Mapped[int] = mapped_column(
        ForeignKey(GuildAutomationConfig.id, ondelete="cascade"), primary_key=True
    )
    name: Mapped[str] = mapped_column(String(50), nullable=False)
    source: Mapped[str] = mapped_column(Text, nullable=False)
    enabled: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)

    __table_args__ = (UniqueConstraint("guild_id", "name"),)

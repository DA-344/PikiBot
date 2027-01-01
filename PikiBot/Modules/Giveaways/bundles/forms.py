"""
PikiBot Noncommercial License 1.1.0

(c) Copyright 2026-present, DA-344
"""

# The forms to change each part of a giveaway. ``panel.py`` opens them and reads the answers.
from __future__ import annotations

from collections.abc import Sequence
from datetime import UTC, datetime

import rcrd

from ..core.durations import short_duration
from ..core.i18n import N_, tr
from ..core.options import COLOR, MAX_CHANNELS, MAX_ROLES, MAX_WIN_ROLES
from ..core.store import GiveawayInfo, Status
from ..core.views import REPEATS, repeat_name

type Fields = list[rcrd.ModalComponentLike]

COLORS = {
    N_("Gold"): (COLOR, "🟤"),
    N_("Blurple"): (0x5865F2, "🔵"),
    N_("Purple"): (0x9B59B6, "🟣"),
    N_("Pink"): (0xE0559F, "🌸"),
    N_("Red"): (0xF0474B, "🔴"),
    N_("Orange"): (0xF2A33A, "🟠"),
    N_("Yellow"): (0xF7D154, "🟡"),
    N_("Green"): (0x2DC770, "🟢"),
    N_("Turquoise"): (0x1ABC9C, "🩵"),
    N_("White"): (0xFFFFFF, "⚪"),
    N_("Gray"): (0x747B8E, "🔘"),
}
_PARAGRAPH = rcrd.TextInputStyle.PARAGRAPH


def _roles(
    custom_id: str,
    roles: Sequence[int],
    maximum: int = MAX_ROLES,
    *,
    required: bool = False,
) -> rcrd.RoleSelect:
    return rcrd.RoleSelect(
        custom_id,
        required=required,
        min_values=int(required),
        max_values=maximum,
        default_values=[
            rcrd.SelectDefaultValue(role, "role") for role in roles[:maximum]
        ],
    )


def _text(custom_id: str, value: object = "", **options: object) -> rcrd.TextInput:
    return rcrd.TextInput(
        custom_id,
        value=str(value) or None,
        **{"required": False, "max_length": 40, **options},  # ty: ignore[invalid-argument-type]
    )


def prize(info: GiveawayInfo) -> tuple[str, Fields]:
    fields: Fields = [
        rcrd.Label(
            tr("What is the prize?"),
            _text("prize", info.prize, required=True, max_length=200),
        ),
        rcrd.Label(
            tr("How many winners?"),
            _text("winners", info.winners, required=True, max_length=2),
            description=tr("From 1 to 50"),
        ),
        rcrd.Label(
            tr("Description"),
            _text("description", info.description, style=_PARAGRAPH, max_length=1000),
            description=tr("Optional. Details of the prize, or how it will be given"),
        ),
    ]
    if info.status == Status.DRAFT:
        fields.append(
            rcrd.Label(
                tr("Who wins?"),
                rcrd.RadioGroup(
                    "kind",
                    [
                        rcrd.ChoiceOption(
                            tr("Drawn at the end"),
                            "draw",
                            description=tr("Everybody can enter until it ends"),
                            default=not info.options.drop,
                        ),
                        rcrd.ChoiceOption(
                            tr("The fastest ones"),
                            "drop",
                            description=tr(
                                "The first ones to press the button win right away"
                            ),
                            default=info.options.drop,
                        ),
                    ],
                ),
            )
        )
    return tr("Prize"), fields


def _join(value: str = "", hint: str | None = None) -> rcrd.Label:
    return rcrd.Label(
        tr("How long can people join?"),
        _text("join", value, placeholder=tr("Until it ends")),
        description=hint
        or tr("Optional. To stop earlier, and choose the winners later"),
    )


def time(info: GiveawayInfo) -> tuple[str, Fields]:
    fields: Fields = []
    now = datetime.now(UTC)
    example = tr("For example: 30m, 2h 30m, 3 days")
    if info.status in (Status.DRAFT, Status.SCHEDULED):
        fields.append(
            rcrd.Label(
                tr("How long does it last?"),
                _text("duration", short_duration(info.duration), required=True),
                description=example,
            )
        )
        if not info.options.drop:
            wait = info.wait
            join = info.duration - wait if 0 < wait < info.duration else 0
            fields.append(_join(short_duration(join)))
        starts = ""
        if info.starts_at is not None and info.starts_at > now:
            starts = short_duration(
                round((info.starts_at - now).total_seconds() / 60) * 60 or 60
            )
        fields.append(
            rcrd.Label(
                tr("When does it start?"),
                _text("starts_in", starts, placeholder=tr("Right away")),
                description=tr(
                    "How long from now. Leave it empty to start it yourself"
                ),
            )
        )
    else:
        left = info.paused_left or 0
        if info.status == Status.RUNNING and info.ends_at is not None:
            left = max(60, round((info.ends_at - now).total_seconds()))
        fields.append(
            rcrd.Label(
                tr("How long until it ends?"),
                _text("duration", short_duration(left), required=True),
                description=example,
            )
        )
        if not info.options.drop:
            join = short_duration(max(0, left - info.wait)) or "0"
            hint = tr("Empty: until it ends. 0: nobody else can join from now on")
            fields.append(_join(join if info.wait else "", hint))
    current = info.options.repeat
    choices = sorted({*REPEATS, current})
    fields.append(
        rcrd.Label(
            tr("Do it again by itself?"),
            rcrd.RadioGroup(
                "repeat",
                [
                    rcrd.ChoiceOption(
                        repeat_name(value), str(value), default=value == current
                    )
                    for value in choices
                ],
            ),
            description=tr("Counted since this one starts"),
        )
    )
    return tr("Time"), fields


def look(info: GiveawayInfo) -> tuple[str, Fields]:
    options = info.options
    colors = {tr(name): value for name, value in COLORS.items()}
    if options.color not in {value for value, _ in colors.values()}:
        colors[tr("Current")] = (options.color, "🎨")
    return tr("Look"), [
        rcrd.Label(
            tr("Color"),
            rcrd.StringSelect(
                "color",
                [
                    rcrd.SelectOption(
                        name, str(value), emoji=emoji, default=value == options.color
                    )
                    for name, (value, emoji) in colors.items()
                ],
            ),
        ),
        rcrd.Label(
            tr("Emoji"),
            _text("emoji", options.emoji, max_length=64, placeholder="🎉"),
            description=tr(
                "A normal one, or one of this server written like <:name:id>"
            ),
        ),
        rcrd.Label(
            tr("Image"),
            _text("image", options.image, max_length=500, placeholder="https://…"),
            description=tr("Optional. The link of an image"),
        ),
        rcrd.Label(
            tr("Role to notify"),
            _roles("ping", [options.ping_role] if options.ping_role else [], 1),
            description=tr("Optional. It is mentioned when the giveaway starts"),
        ),
    ]


def _amount(custom_id: str, value: int, label: str, hint: str) -> rcrd.Label:
    return rcrd.Label(
        label,
        _text(custom_id, value or "", required=True, max_length=6),
        description=hint,
    )


def required_roles(info: GiveawayInfo) -> Fields:
    options = info.options
    return [
        rcrd.Label(
            tr("Which roles?"),
            _roles("roles", options.required_roles, required=True),
        ),
        rcrd.Label(
            tr("If you choose several"),
            rcrd.RadioGroup(
                "match",
                [
                    rcrd.ChoiceOption(
                        tr("Any of them is enough"),
                        "any",
                        default=not options.required_all,
                    ),
                    rcrd.ChoiceOption(
                        tr("All of them are needed"),
                        "all",
                        default=options.required_all,
                    ),
                ],
            ),
        ),
    ]


def blocked_roles(info: GiveawayInfo) -> Fields:
    return [
        rcrd.Label(
            tr("Which roles?"),
            _roles("roles", info.options.blocked_roles, required=True),
            description=tr("Members with any of these roles cannot enter"),
        )
    ]


def messages(info: GiveawayInfo) -> Fields:
    options = info.options
    return [
        _amount(
            "amount",
            options.messages,
            tr("How many messages?"),
            tr("Counted since the giveaway starts"),
        ),
        rcrd.Label(
            tr("In which channels?"),
            rcrd.ChannelSelect(
                "channels",
                channel_types=[
                    rcrd.ChannelType.GUILD_TEXT,
                    rcrd.ChannelType.GUILD_ANNOUNCEMENT,
                    rcrd.ChannelType.GUILD_FORUM,
                    rcrd.ChannelType.GUILD_VOICE,
                ],
                required=False,
                min_values=0,
                max_values=MAX_CHANNELS,
                default_values=[
                    rcrd.SelectDefaultValue(channel, "channel")
                    for channel in options.message_channels
                ],
            ),
            description=tr("Optional. Without any, they count in the whole server"),
        ),
    ]


def voice(info: GiveawayInfo) -> Fields:
    return [
        _amount(
            "amount",
            info.options.voice,
            tr("How many minutes?"),
            tr("Counted since the giveaway starts, while there is someone else"),
        )
    ]


def member_days(info: GiveawayInfo) -> Fields:
    days = info.options.member_days
    return [_amount("amount", days, tr("How many days?"), tr("Since they joined"))]


def account_days(info: GiveawayInfo) -> Fields:
    days = info.options.account_days
    hint = tr("Since they created their Discord account")
    return [_amount("amount", days, tr("How many days?"), hint)]


def win_days(info: GiveawayInfo) -> Fields:
    days = info.options.win_days
    hint = tr("Since they last won a giveaway of this server")
    return [_amount("amount", days, tr("How many days?"), hint)]


def bypass(info: GiveawayInfo) -> tuple[str, Fields]:
    return tr("Who can skip them?"), [
        rcrd.Label(
            tr("Which roles?"),
            _roles("roles", info.options.bypass_roles),
            description=tr("These roles skip every requirement"),
        )
    ]


def perks(info: GiveawayInfo) -> tuple[str, Fields]:
    first = info.options.perks[0] if info.options.perks else None
    fields: Fields = [
        rcrd.Label(
            tr("Roles"),
            rcrd.RoleSelect("roles", min_values=1, max_values=MAX_ROLES),
            description=tr("If someone has several, they are added up"),
        ),
        rcrd.Label(
            tr("Extra tickets for each role"),
            _text(
                "tickets", first.tickets if first else 1, required=True, max_length=3
            ),
            description=tr(
                "With 1 they are twice as likely to win. Write 0 to remove them"
            ),
        ),
    ]
    if info.options.claim:
        fields.append(
            rcrd.Label(
                tr("Extra time to claim the prize"),
                _text("claim", "", placeholder=tr("None")),
                description=tr("Optional. For example: 12h"),
            )
        )
    return tr("Extra tickets"), fields


def winners(info: GiveawayInfo) -> tuple[str, Fields]:
    options = info.options
    return tr("Winners"), [
        rcrd.Label(
            tr("Roles they get"),
            _roles("win_roles", options.win_roles, MAX_WIN_ROLES),
            description=tr("Optional. My role has to be above them"),
        ),
        rcrd.Label(
            tr("Time to claim the prize"),
            _text(
                "claim",
                short_duration(options.claim),
                placeholder=tr("They do not have to"),
            ),
            description=tr(
                "Optional. If they do not press a button in time, someone else wins"
            ),
        ),
        rcrd.Label(
            tr("Tell them in a direct message"), rcrd.Checkbox("dm", default=options.dm)
        ),
        rcrd.Label(
            tr("Message for the winners"),
            _text(
                "win_message",
                options.win_message,
                style=_PARAGRAPH,
                max_length=1000,
                placeholder=tr("Congratulations {winners}! You won {prize}."),
            ),
            description=tr("Optional. You can use {winners}, {prize} and {host}"),
        ),
    ]


SECTIONS = {
    "prize": prize,
    "time": time,
    "look": look,
    "bypass": bypass,
    "perks": perks,
    "winners": winners,
}

NEEDS = {
    "required_roles": required_roles,
    "blocked_roles": blocked_roles,
    "messages": messages,
    "voice": voice,
    "member_days": member_days,
    "account_days": account_days,
    "win_days": win_days,
}
"""The forms of the requirements that have something to choose."""


def new(quick: bool) -> tuple[str, Fields]:
    hint = (
        tr("It starts right away, in this channel")
        if quick
        else tr("You can change everything else before it starts")
    )
    fields: Fields = [
        rcrd.Label(
            tr("What is the prize?"),
            _text("prize", required=True, max_length=200),
        ),
        rcrd.Label(
            tr("How long does it last?"),
            _text("duration", tr("1 day"), required=True),
            description=tr("For example: 30m, 2h 30m, 3 days"),
        ),
        rcrd.Label(
            tr("How many winners?"),
            _text("winners", 1, required=True, max_length=2),
            description=hint,
        ),
    ]
    if not quick:
        fields.insert(2, _join())
    return tr("Quick start") if quick else tr("Build a giveaway"), fields


def reroll(info: GiveawayInfo) -> tuple[str, Fields]:
    chosen = info.current[:25]
    return tr("Change winners"), [
        rcrd.Label(
            tr("Who do you want to replace?"),
            rcrd.StringSelect(
                "chosen",
                [
                    rcrd.SelectOption(
                        winner.name or str(winner.user_id),
                        str(winner.id),
                        default=len(chosen) == 1,
                    )
                    for winner in chosen
                ],
                min_values=1,
                max_values=len(chosen),
            ),
            description=tr("Someone else who entered is drawn for each one"),
        )
    ]

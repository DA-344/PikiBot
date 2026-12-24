"""
PikiBot Noncommercial License 1.1.0

(c) Copyright 2026-present, DA-344
"""

# The forms to change each part of a giveaway. ``panel.py`` opens them and reads the answers.
from __future__ import annotations

from collections.abc import Sequence
from datetime import UTC, datetime

import rcrd

from ..core.durations import DAY, short_duration
from ..core.options import COLOR, MAX_ROLES, MAX_WIN_ROLES
from ..core.store import GiveawayInfo, Status

type Fields = list[rcrd.ModalComponentLike]

COLORS = {
    "Gold": (COLOR, "🟤"),
    "Blurple": (0x5865F2, "🔵"),
    "Purple": (0x9B59B6, "🟣"),
    "Pink": (0xE0559F, "🌸"),
    "Red": (0xF0474B, "🔴"),
    "Orange": (0xF2A33A, "🟠"),
    "Yellow": (0xF7D154, "🟡"),
    "Green": (0x2DC770, "🟢"),
    "Turquoise": (0x1ABC9C, "🩵"),
    "White": (0xFFFFFF, "⚪"),
    "Gray": (0x747B8E, "🔘"),
}
REPEATS = {
    "Never": 0,
    "Every day": DAY,
    "Every week": 7 * DAY,
    "Every two weeks": 14 * DAY,
    "Every 30 days": 30 * DAY,
}
_PARAGRAPH = rcrd.TextInputStyle.PARAGRAPH


def _roles(
    custom_id: str, roles: Sequence[int], maximum: int = MAX_ROLES
) -> rcrd.RoleSelect:
    return rcrd.RoleSelect(
        custom_id,
        required=False,
        min_values=0,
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
            "What is the prize?",
            _text("prize", info.prize, required=True, max_length=200),
        ),
        rcrd.Label(
            "How many winners?",
            _text("winners", info.winners, required=True, max_length=2),
            description="From 1 to 50",
        ),
        rcrd.Label(
            "Description",
            _text("description", info.description, style=_PARAGRAPH, max_length=1000),
            description="Optional. Details of the prize, or how it will be given",
        ),
    ]
    if info.status == Status.DRAFT:
        fields.append(
            rcrd.Label(
                "Who wins?",
                rcrd.RadioGroup(
                    "kind",
                    [
                        rcrd.ChoiceOption(
                            "Drawn at the end",
                            "draw",
                            description="Everybody can enter until it ends",
                            default=not info.options.drop,
                        ),
                        rcrd.ChoiceOption(
                            "The fastest ones",
                            "drop",
                            description="The first ones to press the button win right away",
                            default=info.options.drop,
                        ),
                    ],
                ),
            )
        )
    return "Prize", fields


def time(info: GiveawayInfo) -> tuple[str, Fields]:
    fields: Fields = []
    now = datetime.now(UTC)
    example = "For example: 30m, 2h 30m, 3 days"
    if info.status in (Status.DRAFT, Status.SCHEDULED):
        fields.append(
            rcrd.Label(
                "How long does it last?",
                _text("duration", short_duration(info.duration), required=True),
                description=example,
            )
        )
        starts = ""
        if info.starts_at is not None and info.starts_at > now:
            starts = short_duration(
                round((info.starts_at - now).total_seconds() / 60) * 60 or 60
            )
        fields.append(
            rcrd.Label(
                "When does it start?",
                _text("starts_in", starts, placeholder="Right away"),
                description="How long from now. Leave it empty to start it yourself",
            )
        )
    else:
        left = info.paused_left or 0
        if info.status == Status.RUNNING and info.ends_at is not None:
            left = max(60, round((info.ends_at - now).total_seconds()))
        fields.append(
            rcrd.Label(
                "How long until it ends?",
                _text("duration", short_duration(left), required=True),
                description=example,
            )
        )
    current = info.options.repeat
    choices = dict(REPEATS)
    if current not in choices.values():
        choices[f"Every {short_duration(current)}"] = current
    fields.append(
        rcrd.Label(
            "Do it again by itself?",
            rcrd.RadioGroup(
                "repeat",
                [
                    rcrd.ChoiceOption(name, str(value), default=value == current)
                    for name, value in choices.items()
                ],
            ),
            description="Counted since this one starts",
        )
    )
    return "Time", fields


def look(info: GiveawayInfo) -> tuple[str, Fields]:
    options = info.options
    colors = dict(COLORS)
    if options.color not in {value for value, _ in colors.values()}:
        colors[f"Current (#{options.color:06X})"] = (options.color, "🎨")
    return "Look", [
        rcrd.Label(
            "Color",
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
            "Emoji",
            _text("emoji", options.emoji, max_length=64, placeholder="🎉"),
            description="A normal one, or one of this server written like <:name:id>",
        ),
        rcrd.Label(
            "Image",
            _text("image", options.image, max_length=500, placeholder="https://…"),
            description="Optional. The link of an image",
        ),
        rcrd.Label(
            "Role to notify",
            _roles("ping", [options.ping_role] if options.ping_role else [], 1),
            description="Optional. It is mentioned when the giveaway starts",
        ),
    ]


def roles(info: GiveawayInfo) -> tuple[str, Fields]:
    options = info.options
    return "Roles", [
        rcrd.Label(
            "Who can enter?",
            _roles("required", options.required_roles),
            description="Leave it empty so that everybody can",
        ),
        rcrd.Label(
            "If you chose several roles",
            rcrd.RadioGroup(
                "match",
                [
                    rcrd.ChoiceOption(
                        "Any of them is enough", "any", default=not options.required_all
                    ),
                    rcrd.ChoiceOption(
                        "All of them are needed", "all", default=options.required_all
                    ),
                ],
            ),
        ),
        rcrd.Label(
            "Who cannot enter?",
            _roles("blocked", options.blocked_roles),
            description="Members with any of these roles",
        ),
        rcrd.Label(
            "Who can always enter?",
            _roles("bypass", options.bypass_roles),
            description="These roles skip every requirement",
        ),
    ]


def rules(info: GiveawayInfo) -> tuple[str, Fields]:
    options = info.options

    def number(custom_id: str, value: int, label: str, description: str) -> rcrd.Label:
        return rcrd.Label(
            label,
            _text(custom_id, value or "", max_length=6, placeholder="Not needed"),
            description=description,
        )

    return "Requirements", [
        number(
            "messages",
            options.messages,
            "Messages to send",
            "Counted since the giveaway starts",
        ),
        number(
            "member_days",
            options.member_days,
            "Days in the server",
            "Since they joined",
        ),
        number(
            "account_days",
            options.account_days,
            "Age of the account, in days",
            "Useful against fake accounts",
        ),
        number(
            "win_days",
            options.win_days,
            "Days without winning",
            "So that the same ones do not always win",
        ),
        rcrd.Label(
            "Only for server boosters",
            rcrd.Checkbox("boosting", default=options.boosting),
        ),
    ]


def perks(info: GiveawayInfo) -> tuple[str, Fields]:
    first = info.options.perks[0] if info.options.perks else None
    fields: Fields = [
        rcrd.Label(
            "Roles",
            rcrd.RoleSelect("roles", min_values=1, max_values=MAX_ROLES),
            description="If someone has several, they are added up",
        ),
        rcrd.Label(
            "Extra tickets for each role",
            _text(
                "tickets", first.tickets if first else 1, required=True, max_length=3
            ),
            description="With 1 they are twice as likely to win. Write 0 to remove them",
        ),
    ]
    if info.options.claim:
        fields.append(
            rcrd.Label(
                "Extra time to claim the prize",
                _text("claim", "", placeholder="None"),
                description="Optional. For example: 12h",
            )
        )
    return "Extra tickets", fields


def winners(info: GiveawayInfo) -> tuple[str, Fields]:
    options = info.options
    return "Winners", [
        rcrd.Label(
            "Roles they get",
            _roles("win_roles", options.win_roles, MAX_WIN_ROLES),
            description="Optional. My role has to be above them",
        ),
        rcrd.Label(
            "Time to claim the prize",
            _text(
                "claim",
                short_duration(options.claim),
                placeholder="They do not have to",
            ),
            description="Optional. If they do not press a button in time, someone else wins",
        ),
        rcrd.Label(
            "Tell them in a direct message", rcrd.Checkbox("dm", default=options.dm)
        ),
        rcrd.Label(
            "Message for the winners",
            _text(
                "win_message",
                options.win_message,
                style=_PARAGRAPH,
                max_length=1000,
                placeholder="Congratulations {winners}! You won {prize}.",
            ),
            description="Optional. You can use {winners}, {prize} and {host}",
        ),
    ]


SECTIONS = {
    "prize": prize,
    "time": time,
    "look": look,
    "roles": roles,
    "rules": rules,
    "perks": perks,
    "winners": winners,
}


def reroll(info: GiveawayInfo) -> tuple[str, Fields]:
    chosen = info.current[:25]
    return "Change winners", [
        rcrd.Label(
            "Who do you want to replace?",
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
            description="Someone else who entered is drawn for each one",
        )
    ]

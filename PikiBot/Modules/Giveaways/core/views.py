"""
PikiBot Noncommercial License 1.1.0

(c) Copyright 2026-present, DA-344
"""

# What people see. Custom IDs have everything the listeners in ``bundles`` need, so buttons never expire.
from __future__ import annotations

from collections.abc import Sequence
from datetime import datetime
from typing import Any

import rcrd

from .durations import format_duration
from .options import Options
from .rules import Check, describe, plural
from .store import OPEN, GiveawayInfo, Status, WinnerInfo, WinnerStatus

type Parts = list[rcrd.MessageComponent]

COMPONENTS_V2 = rcrd.MessageFlags.IS_COMPONENTS_V2
NO_PINGS: dict[str, Any] = {"parse": []}
ERROR_COLOR = 0xD83C3E
OK_COLOR = 0x2DC770
PRIMARY = rcrd.ButtonStyle.PRIMARY
SECONDARY = rcrd.ButtonStyle.SECONDARY
SUCCESS = rcrd.ButtonStyle.SUCCESS
DANGER = rcrd.ButtonStyle.DANGER
PAGE_SIZE = 6
PEOPLE_SIZE = 20

_BADGES = {
    WinnerStatus.CLAIMED: " ✅",
    WinnerStatus.PENDING: " ⏳",
}
_STATUS = {
    Status.DRAFT: "📝 Draft",
    Status.SCHEDULED: "🗓️ Scheduled",
    Status.RUNNING: "🟢 Running",
    Status.PAUSED: "⏸️ Paused",
    Status.DRAWING: "🎲 Choosing the winners",
    Status.ANNOUNCING: "🎲 Choosing the winners",
    Status.ENDED: "🏁 Ended",
    Status.CANCELLED: "🚫 Cancelled",
}


def when(value: datetime | None, style: str = "R") -> str:
    return f"<t:{int(value.timestamp())}:{style}>" if value is not None else "soon"


def button(
    action: str,
    value: object,
    label: str | None,
    emoji: str | None = None,
    *,
    style: rcrd.ButtonStyle = SECONDARY,
    disabled: bool = False,
) -> rcrd.Button:
    return rcrd.Button(
        custom_id=f"gw:{action}:{value}",
        label=label,
        emoji=emoji,
        style=style,
        disabled=disabled,
    )


def card(text: str, color: int | None = None) -> Parts:
    return [rcrd.Container([rcrd.TextDisplay(text[:3900])], accent_color=color)]


def _link(info: GiveawayInfo) -> list[rcrd.Button]:
    if info.url is None:
        return []
    return [
        rcrd.Button(
            url=info.url, label="Go to the giveaway", style=rcrd.ButtonStyle.LINK
        )
    ]


# -- the giveaway


def _perks(options: Options) -> str:
    lines = []
    for perk in options.perks:
        gains = []
        if perk.tickets:
            gains.append(f"+{plural(perk.tickets, 'ticket')}")
        if perk.claim and options.claim:
            gains.append(f"+{format_duration(perk.claim)} to claim")
        if gains:
            lines.append(f"- <@&{perk.role}> {', '.join(gains)}")
    return "\n".join(lines)


def _winner_list(winners: Sequence[WinnerInfo]) -> str:
    return ", ".join(f"{w.mention}{_BADGES.get(w.status, '')}" for w in winners)


def _headline(info: GiveawayInfo) -> str:
    options = info.options
    prizes = plural(info.winners, "winner")
    lines = []
    if options.drop and info.status in (Status.DRAFT, Status.SCHEDULED, *OPEN):
        first = (
            "The first one to press the button wins"
            if info.winners == 1
            else f"The first {info.winners} to press the button win"
        )
        lines.append(f"⚡ **{first}!**")
        prizes = ""
        if info.current:
            left = info.winners - len(info.current)
            lines.append(f"🏆 {_winner_list(info.current)} ({left} left)")
    match info.status:
        case Status.DRAFT | Status.SCHEDULED:
            lines.append(f"⏰ Ends {format_duration(info.duration)} after it starts")
        case Status.RUNNING:
            lines.append(f"⏰ Ends {when(info.ends_at)} ({when(info.ends_at, 'f')})")
        case Status.PAUSED:
            left = format_duration(info.paused_left or 0)
            lines.append(f"⏸️ **Paused**, with {left} left")
        case Status.DRAWING:
            lines.append("🎲 Choosing the winners…")
        case Status.CANCELLED:
            lines.append("🚫 **This giveaway was cancelled**")
        case _:
            lines.append(f"🏁 Ended {when(info.ended_at)}")
            current = info.current
            if current:
                word = "Winner" if len(current) == 1 else "Winners"
                lines.append(f"🏆 **{word}:** {_winner_list(current)}")
            else:
                lines.append("🏆 Nobody won")
            prizes = ""
    if prizes and info.status != Status.CANCELLED:
        lines.append(f"🏆 {prizes}")
    lines.append(f"👤 Hosted by <@{info.host_id}>")
    return "\n".join(lines)


def giveaway_body(info: GiveawayInfo) -> rcrd.Container:
    options = info.options
    text = f"## {options.emoji} {info.prize}"
    if info.description:
        text += f"\n{info.description}"
    body: Parts = [rcrd.TextDisplay(text)]
    if options.image:
        body.append(rcrd.MediaGallery([options.image]))
    body += [rcrd.Separator(), rcrd.TextDisplay(_headline(info))]
    details = []
    if info.status not in (Status.ENDED, Status.ANNOUNCING, Status.CANCELLED):
        if requirements := describe(options):
            title = "**To enter, you have to:**"
            details.append("\n".join([title, *(f"- {line}" for line in requirements)]))
            if options.bypass_roles:
                roles = ", ".join(f"<@&{role}>" for role in options.bypass_roles)
                details[-1] += f"\n-# {roles} can always enter."
        if perks := _perks(options):
            details.append(f"**With these roles you get more:**\n{perks}")
        if options.claim:
            details.append(
                f"-# Winners have {format_duration(options.claim)} to claim the prize."
            )
    if details:
        body += [rcrd.Separator(), rcrd.TextDisplay("\n\n".join(details))]
    return rcrd.Container(body, accent_color=options.color)


def giveaway_message(info: GiveawayInfo) -> Parts:
    """Build the message of a giveaway in its channel."""
    parts: Parts = [giveaway_body(info)]
    if info.options.ping_role and info.status in OPEN:
        parts.insert(0, rcrd.TextDisplay(f"<@&{info.options.ping_role}>"))
    people = f" · {info.entries:,}" if info.entries else ""
    row = []
    if info.status in OPEN:
        closed = info.status == Status.PAUSED
        if info.options.drop:
            row.append(
                button(
                    "enter",
                    info.id,
                    "Catch it!",
                    info.options.emoji,
                    style=SUCCESS,
                    disabled=closed,
                )
            )
        else:
            row.append(
                button(
                    "enter",
                    info.id,
                    f"Enter{people}",
                    info.options.emoji,
                    style=PRIMARY,
                    disabled=closed,
                )
            )
            row.append(button("people", f"{info.id}:0", "Participants", "👥"))
    elif info.status in (Status.DRAWING, Status.ANNOUNCING, Status.ENDED):
        row.append(button("people", f"{info.id}:0", f"Participants{people}", "👥"))
    if row:
        parts.append(rcrd.ActionRow([*row, button("manage", info.id, None, "⚙️")]))
    return parts


# -- the results


def announcement(
    info: GiveawayInfo, winners: Sequence[WinnerInfo], replaced: Sequence[WinnerInfo]
) -> Parts:
    """Congratulate the new winners, or say that there are none."""
    options = info.options
    expired = [w for w in replaced if w.status == WinnerStatus.PENDING]
    lines = []
    if expired:
        names = ", ".join(w.mention for w in expired)
        lines.append(f"⏳ {names} did not claim the prize in time.\n")
    if not winners:
        if replaced:
            lines.append("Nobody else who entered can win, so there is no replacement.")
        else:
            reason = (
                "Nobody who entered could win" if info.entries else "Nobody entered"
            )
            lines.append(f"## {info.prize}\n{reason} this time.")
        return [
            *card("\n".join(lines), options.color),
            *([rcrd.ActionRow(_link(info))] if info.url else []),
        ]
    mentions = ", ".join(w.mention for w in winners)
    lines.append("## 🎉 New winner!" if replaced else "## 🎉 Congratulations!")
    if options.win_message:
        lines.append(fill(options.win_message, info, mentions))
    else:
        lines.append(f"{mentions}\nYou won **{info.prize}**!")
    dates = {w.claim_by for w in winners if w.claim_by is not None}
    if len(dates) == 1:
        end = when(next(iter(dates)))
        lines.append(f"\n🎁 Press the button to claim it. Your time ends {end}.")
    elif dates:
        lines.append("\n🎁 Press the button to claim it before your time ends:")
        lines += [
            f"- {w.mention} {when(w.claim_by)}"
            for w in winners
            if w.claim_by is not None
        ]
    if not replaced and not options.drop and info.entries > 1:
        lines.append(f"-# {plural(info.entries, 'participant')}")
    row = (
        [button("claim", info.id, "Claim the prize", "🎁", style=SUCCESS)]
        if dates
        else []
    )
    row += _link(info)
    parts = card("\n".join(lines), options.color)
    if row:
        parts.append(rcrd.ActionRow(row))
    return parts


def fill(text: str, info: GiveawayInfo, winners: str) -> str:
    """Replace the placeholders of a custom message."""
    for name, value in (
        ("{winners}", winners),
        ("{winner}", winners),
        ("{prize}", info.prize),
        ("{host}", f"<@{info.host_id}>"),
    ):
        text = text.replace(name, value)
    return text


def private_win(info: GiveawayInfo, winner: WinnerInfo, server: str) -> Parts:
    """Tell a winner in their direct messages."""
    text = f"## 🎉 You won!\nYou won **{info.prize}** in **{server}**."
    if winner.claim_by is not None:
        text += f"\nGo to the server and claim it: it ends {when(winner.claim_by)}."
    url = info.url
    if info.announcement_id is not None:
        url = f"https://discord.com/channels/{info.guild_id}/{info.channel_id}/{info.announcement_id}"
    parts = card(text, info.options.color)
    if url is not None:
        label = "Claim the prize" if winner.claim_by is not None else "See it"
        parts.append(
            rcrd.ActionRow(
                [rcrd.Button(url=url, label=label, style=rcrd.ButtonStyle.LINK)]
            )
        )
    return parts


# -- answers to whoever enters


def entered(info: GiveawayInfo, tickets: int, odds: float, *, new: bool) -> Parts:
    title = "You are in, good luck!" if new else "You are already in"
    lines = [f"### {info.options.emoji} {title}"]
    if tickets > 1:
        lines.append(f"You have **{plural(tickets, 'ticket')}** thanks to your roles.")
    if odds == 1:
        lines.append("For now, there are enough prizes for everyone who entered.")
    else:
        percent = "over 99%" if odds > 0.99 else f"{odds * 100:.2g}%"
        lines.append(
            f"With the people who entered so far, your chance is **{percent}**."
        )
    if info.options.claim:
        lines.append("-# If you win, remember to claim the prize in time.")
    return [
        *card("\n".join(lines), info.options.color),
        rcrd.ActionRow([button("leave", info.id, "Leave the giveaway", "🚪")]),
    ]


def rejected(checks: Sequence[Check]) -> Parts:
    lines = ["### You cannot enter yet"]
    for item in checks:
        detail = f" ({item.detail})" if item.detail else ""
        lines.append(f"{'✅' if item.ok else '❌'} {item.text}{detail}")
    lines.append("-# When you have everything, press the button again.")
    return card("\n".join(lines), ERROR_COLOR)


def people(info: GiveawayInfo, rows: Sequence[tuple[int, int]], page: int) -> Parts:
    last = max(0, (info.entries - 1) // PEOPLE_SIZE)
    if not rows:
        return card(
            "Nobody has entered yet. You could be the first one!", info.options.color
        )
    start = page * PEOPLE_SIZE + 1
    lines = [f"### 👥 {plural(info.entries, 'participant')}"]
    for number, (user_id, tickets) in enumerate(rows, start):
        extra = f" · {tickets} tickets" if tickets > 1 else ""
        lines.append(f"{number}. <@{user_id}>{extra}")
    parts = card("\n".join(lines), info.options.color)
    if last:
        parts.append(
            rcrd.ActionRow(
                [
                    button(
                        "people", f"{info.id}:{page - 1}", None, "◀️", disabled=page <= 0
                    ),
                    rcrd.Button(
                        custom_id="gw:none",
                        label=f"{page + 1} / {last + 1}",
                        style=SECONDARY,
                        disabled=True,
                    ),
                    button(
                        "people",
                        f"{info.id}:{page + 1}",
                        None,
                        "▶️",
                        disabled=page >= last,
                    ),
                ]
            )
        )
    return parts


# -- the panels of the managers


def _summary(info: GiveawayInfo) -> str:
    match info.status:
        case Status.RUNNING:
            detail = f"ends {when(info.ends_at)}"
        case Status.PAUSED:
            detail = f"{format_duration(info.paused_left or 0)} left"
        case Status.SCHEDULED:
            detail = f"starts {when(info.starts_at)}"
        case Status.ENDED | Status.CANCELLED:
            detail = when(info.ended_at)
        case _:
            detail = ""
    parts = [_STATUS[info.status], detail, f"<#{info.channel_id}>"]
    if info.entries:
        parts.append(plural(info.entries, "participant"))
    return " · ".join(filter(None, parts))


def hub(found: Sequence[GiveawayInfo], page: int, notice: str | None = None) -> Parts:
    """Build the main panel: every giveaway of the server, and a button to create one."""
    last = max(0, (len(found) - 1) // PAGE_SIZE)
    page = min(max(page, 0), last)
    body: Parts = [rcrd.TextDisplay("## 🎉 Giveaways")]
    if not found:
        body.append(
            rcrd.TextDisplay(
                "There are none yet. Press **New giveaway**: you will see how it looks before anybody else does."
            )
        )
    for info in found[page * PAGE_SIZE : (page + 1) * PAGE_SIZE]:
        text = f"**{info.prize}**\n{_summary(info)}"
        if info.problem:
            text += f"\n⚠️ {info.problem}"
        body.append(rcrd.Section([text], button("manage", info.id, "Manage")))
    row = [
        button("new", 0, "New giveaway", "➕", style=PRIMARY),
        button("settings", 0, "Settings", "⚙️"),
    ]
    if last:
        row += [
            button("hub", page - 1, None, "◀️", disabled=page <= 0),
            button(
                "hub", page + 1, f"{page + 1} / {last + 1}", "▶️", disabled=page >= last
            ),
        ]
    return [
        *(card(notice, OK_COLOR) if notice else []),
        rcrd.Container(body, accent_color=0xD69660),
        rcrd.ActionRow(row),
    ]


def _behind(info: GiveawayInfo) -> str:
    """Describe the settings that the preview does not show."""
    options = info.options
    lines = []
    if options.win_roles:
        roles = ", ".join(f"<@&{role}>" for role in options.win_roles)
        lines.append(f"Winners get {roles}.")
    lines.append(
        "Winners also get a direct message."
        if options.dm
        else "Winners do not get a direct message."
    )
    if options.win_message:
        lines.append("There is a custom message for the winners.")
    if options.repeat:
        lines.append(
            f"It repeats every {format_duration(options.repeat).removeprefix('1 ')}."
        )
    if info.status in (Status.DRAFT, Status.SCHEDULED) and info.starts_at is not None:
        lines.append(f"It starts {when(info.starts_at)}.")
    return "\n".join(f"-# {line}" for line in lines)


def editor(info: GiveawayInfo, notice: str | None = None) -> Parts:
    """Show the giveaway exactly as it will look, with buttons to change each part."""
    draft = info.status == Status.DRAFT
    title = "Preview" if draft else "Editing"
    hint = "Only you can see this." if draft else "Changes are applied right away."

    def edit(section: str, label: str, emoji: str) -> rcrd.Button:
        return button("edit", f"{info.id}:{section}", label, emoji)

    controls: Parts = [
        rcrd.TextDisplay(f"{_behind(info)}"),
        rcrd.ActionRow(
            [
                edit("prize", "Prize", "🎁"),
                edit("time", "Time", "⏰"),
                edit("look", "Look", "🎨"),
            ]
        ),
        rcrd.ActionRow(
            [
                edit("roles", "Roles", "🎭"),
                edit("rules", "Requirements", "✅"),
                edit("perks", "Extra tickets", "🎟️"),
                edit("winners", "Winners", "🏆"),
            ]
        ),
    ]
    if draft or info.status == Status.SCHEDULED:
        controls.append(
            rcrd.ActionRow(
                [
                    rcrd.ChannelSelect(
                        f"gw:channel:{info.id}",
                        channel_types=[
                            rcrd.ChannelType.GUILD_TEXT,
                            rcrd.ChannelType.GUILD_ANNOUNCEMENT,
                        ],
                        placeholder="Channel of the giveaway",
                        default_values=[
                            rcrd.SelectDefaultValue(info.channel_id, "channel")
                        ],
                    )
                ]
            )
        )
    if draft:
        start = "Schedule it" if info.starts_at is not None else "Start now"
        row = [
            button("launch", info.id, start, "🚀", style=SUCCESS),
            button("default", info.id, "Use as default", "📌"),
            button("discard", info.id, "Discard", "🗑️"),
        ]
    else:
        row = [button("manage", info.id, "Done", "✔️", style=PRIMARY)]
    return [
        *(card(f"⚠️ {info.problem}", ERROR_COLOR) if info.problem else []),
        *(card(notice, OK_COLOR) if notice else []),
        rcrd.TextDisplay(f"### {title}\n-# {hint}"),
        giveaway_body(info),
        rcrd.Container(controls),
        rcrd.ActionRow(row),
    ]


def manage(
    info: GiveawayInfo, notice: str | None = None, *, confirm: str | None = None
) -> Parts:
    """Build the panel of one giveaway, with what can be done now."""
    lines = [f"## {info.prize}", _summary(info)]
    if info.problem:
        lines.append(f"⚠️ {info.problem}")
    current = info.current
    if current:
        lines.append(f"🏆 {_winner_list(current)}")
    if any(w.status == WinnerStatus.PENDING for w in current):
        lines.append("-# ⏳ has not claimed the prize yet · ✅ already did")
    row: list[rcrd.Button] = []
    more: list[rcrd.Button] = [
        button("hub", 0, "All giveaways", "↩️"),
        button("manage", info.id, None, "🔄"),
        *_link(info),
    ]

    def do(
        action: str, label: str, emoji: str, style: rcrd.ButtonStyle = SECONDARY
    ) -> rcrd.Button:
        return button("do", f"{info.id}:{action}", label, emoji, style=style)

    if confirm is not None:
        question, label = {
            "end": ("Choose the winners now?", "Yes, choose them"),
            "cancel": ("Cancel it without any winner?", "Yes, cancel it"),
            "delete": (
                "Delete it from the list? This cannot be undone.",
                "Yes, delete it",
            ),
        }[confirm]
        lines.append(f"\n**{question}**")
        row = [
            do(f"{confirm}!", label, "✔️", DANGER),
            button("manage", info.id, "Go back", "↩️"),
        ]
        more = []
    else:
        edit = button("edit", f"{info.id}:all", "Edit", "✏️")
        match info.status:
            case Status.RUNNING:
                row = [
                    do("end", "End now", "🏁", PRIMARY),
                    do("pause", "Pause", "⏸️"),
                    edit,
                    do("cancel", "Cancel", "🚫"),
                ]
            case Status.PAUSED:
                row = [
                    do("resume", "Resume", "▶️", SUCCESS),
                    do("end", "End now", "🏁"),
                    edit,
                    do("cancel", "Cancel", "🚫"),
                ]
            case Status.SCHEDULED:
                row = [
                    do("start", "Start now", "🚀", SUCCESS),
                    edit,
                    do("cancel", "Cancel", "🚫"),
                ]
            case Status.ENDED:
                if current:
                    row.append(do("reroll", "Change winners", "🎲", PRIMARY))
                row += [
                    do("copy", "Do it again", "🔁"),
                    do("delete", "Delete", "🗑️"),
                ]
            case Status.CANCELLED:
                row = [
                    do("copy", "Do it again", "🔁", PRIMARY),
                    do("delete", "Delete", "🗑️"),
                ]
    return [
        *(card(notice, OK_COLOR) if notice else []),
        *card("\n".join(lines), info.options.color),
        *([rcrd.ActionRow(row)] if row else []),
        *([rcrd.ActionRow(more)] if more else []),
    ]


def settings_panel(
    manager_roles: Sequence[int],
    blocked: Sequence[int],
    has_defaults: bool,
    notice: str | None = None,
) -> Parts:
    names = ", ".join(f"<@{user}>" for user in blocked[:50])
    if len(blocked) > 50:
        names += f" and {len(blocked) - 50} more"
    defaults = (
        "New giveaways start with the settings you saved with **Use as default**."
        if has_defaults
        else "To save the settings of a giveaway for the next ones, press **Use as default** while you create it."
    )
    return [
        *(card(notice, OK_COLOR) if notice else []),
        rcrd.Container(
            [
                rcrd.TextDisplay("## ⚙️ Settings"),
                rcrd.TextDisplay(
                    "**Giveaway managers**\nThey can create and manage giveaways without the Manage Server permission."
                ),
                rcrd.ActionRow(
                    [
                        rcrd.RoleSelect(
                            "gw:managers",
                            placeholder="Choose roles",
                            min_values=0,
                            max_values=10,
                            default_values=[
                                rcrd.SelectDefaultValue(role, "role")
                                for role in manager_roles[:10]
                            ],
                        )
                    ]
                ),
                rcrd.TextDisplay(
                    f"**Blocked members**\nThey cannot enter or win. {names or 'There are none.'}"
                ),
                rcrd.ActionRow(
                    [
                        rcrd.UserSelect(
                            "gw:blocked",
                            placeholder="Choose who to block or unblock",
                            max_values=10,
                        )
                    ]
                ),
                rcrd.TextDisplay(f"**Default settings**\n{defaults}"),
            ],
            accent_color=0xD69660,
        ),
        rcrd.ActionRow(
            [
                button("hub", 0, "All giveaways", "↩️"),
                *(
                    [button("reset", 0, "Forget the default settings", "🧹")]
                    if has_defaults
                    else []
                ),
            ]
        ),
    ]

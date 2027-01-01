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

from .durations import DAY, format_duration
from .i18n import N_, tr, tr_count, tr_problem
from .options import CHOICES, Options
from .rules import Check, describe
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
REPEATS = {
    0: N_("Never"),
    DAY: N_("Every day"),
    7 * DAY: N_("Every week"),
    14 * DAY: N_("Every two weeks"),
    30 * DAY: N_("Every 30 days"),
}
REQUIREMENTS = {
    "required_roles": (
        "🎭",
        N_("Have a role"),
        N_("One of the roles you choose, or all of them"),
    ),
    "blocked_roles": (
        "⛔",
        N_("Not have a role"),
        N_("Members with any of these roles cannot enter"),
    ),
    "messages": (
        "💬",
        N_("Send messages"),
        N_("Anywhere, or only in the channels you choose"),
    ),
    "voice": (
        "🎙️",
        N_("Spend time in voice"),
        N_("With other people. Being alone or deafened does not count"),
    ),
    "boosting": ("💎", N_("Boost the server"), N_("While the giveaway lasts")),
    "tag": (
        "🏷️",
        N_("Wear the server tag"),
        N_("Next to their name, if this server has a tag"),
    ),
    "member_days": ("📅", N_("Be here for some time"), N_("Days since they joined")),
    "account_days": (
        "🛡️",
        N_("Have an old enough account"),
        N_("Useful against fake accounts"),
    ),
    "win_days": (
        "🔁",
        N_("Not have won recently"),
        N_("So that the same ones do not always win"),
    ),
}
"""What can be needed to enter, with the names of the options."""
_STATUS = {
    Status.DRAFT: N_("📝 Draft"),
    Status.SCHEDULED: N_("🗓️ Scheduled"),
    Status.RUNNING: N_("🟢 Running"),
    Status.PAUSED: N_("⏸️ Paused"),
    Status.DRAWING: N_("🎲 Choosing the winners"),
    Status.ANNOUNCING: N_("🎲 Choosing the winners"),
    Status.ENDED: N_("🏁 Ended"),
    Status.CANCELLED: N_("🚫 Cancelled"),
}


def when(value: datetime | None, style: str = "R") -> str:
    return f"<t:{int(value.timestamp())}:{style}>" if value is not None else tr("soon")


def repeat_name(seconds: int) -> str:
    if seconds in REPEATS:
        return tr(REPEATS[seconds])
    return tr("Every {time}", time=format_duration(seconds))


def _people(amount: int) -> str:
    return tr_count(amount, N_("{n} participant"), N_("{n} participants"))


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
            url=info.url, label=tr("Go to the giveaway"), style=rcrd.ButtonStyle.LINK
        )
    ]


# -- the giveaway


def _perks(options: Options) -> str:
    lines = []
    for perk in options.perks:
        gains = []
        if perk.tickets:
            gains.append(tr_count(perk.tickets, N_("+{n} ticket"), N_("+{n} tickets")))
        if perk.claim and options.claim:
            gains.append(tr("+{time} to claim", time=format_duration(perk.claim)))
        if gains:
            lines.append(f"- <@&{perk.role}> {', '.join(gains)}")
    return "\n".join(lines)


def _winner_list(winners: Sequence[WinnerInfo]) -> str:
    return ", ".join(f"{w.mention}{_BADGES.get(w.status, '')}" for w in winners)


def _headline(info: GiveawayInfo) -> str:
    options = info.options
    prizes = tr_count(info.winners, N_("{n} winner"), N_("{n} winners"))
    lines = []
    if options.drop and info.status in (Status.DRAFT, Status.SCHEDULED, *OPEN):
        first = (
            tr("The first one to press the button wins")
            if info.winners == 1
            else tr("The first {n} to press the button win", n=info.winners)
        )
        lines.append(f"⚡ **{first}!**")
        prizes = ""
        if info.current:
            left = info.winners - len(info.current)
            lines.append(f"🏆 {_winner_list(info.current)} ({tr('{n} left', n=left)})")
    match info.status:
        case Status.DRAFT | Status.SCHEDULED:
            time = format_duration(info.duration)
            if 0 < info.wait < info.duration:
                join = format_duration(info.duration - info.wait)
                lines.append(tr("🚪 Time to join: {time}", time=join))
            lines.append(tr("⏰ It lasts {time}", time=time))
        case Status.RUNNING:
            if info.closed:
                lines.append(tr("🔒 **Nobody else can join**"))
            elif info.closes_at is not None:
                lines.append(
                    tr("🚪 You can join until {when}", when=when(info.closes_at, "f"))
                    + f" ({when(info.closes_at)})"
                )
            lines.append(
                tr("⏰ Ends {when}", when=when(info.ends_at))
                + f" ({when(info.ends_at, 'f')})"
            )
        case Status.PAUSED:
            left = format_duration(info.paused_left or 0)
            lines.append(tr("⏸️ **Paused**. Time left: {time}", time=left))
        case Status.DRAWING:
            lines.append(tr("🎲 Choosing the winners…"))
        case Status.CANCELLED:
            lines.append(tr("🚫 **This giveaway was cancelled**"))
        case _:
            lines.append(tr("🏁 Ended {when}", when=when(info.ended_at)))
            current = info.current
            if current:
                word = tr("Winner") if len(current) == 1 else tr("Winners")
                lines.append(f"🏆 **{word}:** {_winner_list(current)}")
            else:
                lines.append(tr("🏆 Nobody won"))
            prizes = ""
    if prizes and info.status != Status.CANCELLED:
        lines.append(f"🏆 {prizes}")
    lines.append(tr("👤 Hosted by {host}", host=f"<@{info.host_id}>"))
    return "\n".join(lines)


def _split(options: Options) -> tuple[dict[str, str], dict[str, str]]:
    """The requirements of which only one is needed, and the ones that always are."""
    always = describe(options)
    if not options.any_of:
        return {}, always
    return {name: always.pop(name) for name in CHOICES if name in always}, always


def _needed(options: Options) -> str:
    """Explain who can enter."""
    choices, always = _split(options)
    lines = []
    if choices:
        lines = [tr("**To enter, you have to do one of these:**")]
        lines += [f"- {text}" for text in choices.values()]
    if always:
        title = tr("**And also:**") if choices else tr("**To enter, you have to:**")
        lines += [title, *(f"- {text}" for text in always.values())]
    if options.bypass_roles:
        roles = ", ".join(f"<@&{role}>" for role in options.bypass_roles)
        lines.append(tr("-# {roles} can always enter.", roles=roles))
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
        if describe(options):
            details.append(_needed(options))
        if perks := _perks(options):
            title = tr("**With these roles you get more:**")
            details.append(f"{title}\n{perks}")
        if options.claim:
            details.append(
                tr(
                    "-# Winners have {time} to claim the prize.",
                    time=format_duration(options.claim),
                )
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
        closed = info.status == Status.PAUSED or info.closed
        if info.options.drop:
            row.append(
                button(
                    "enter",
                    info.id,
                    tr("Catch it!"),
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
                    tr("Enter") + people,
                    info.options.emoji,
                    style=PRIMARY,
                    disabled=closed,
                )
            )
            row.append(button("people", f"{info.id}:0", tr("Participants"), "👥"))
    elif info.status in (Status.DRAWING, Status.ANNOUNCING, Status.ENDED):
        row.append(button("people", f"{info.id}:0", tr("Participants") + people, "👥"))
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
        lines.append(
            tr("⏳ {names} did not claim the prize in time.", names=names) + "\n"
        )
    if not winners:
        if replaced:
            lines.append(
                tr("Nobody else who entered can win, so there is no replacement.")
            )
        else:
            reason = (
                tr("Nobody who entered could win this time.")
                if info.entries
                else tr("Nobody entered this time.")
            )
            lines.append(f"## {info.prize}\n{reason}")
        return [
            *card("\n".join(lines), options.color),
            *([rcrd.ActionRow(_link(info))] if info.url else []),
        ]
    mentions = ", ".join(w.mention for w in winners)
    lines.append(tr("## 🎉 New winner!") if replaced else tr("## 🎉 Congratulations!"))
    if options.win_message:
        lines.append(fill(options.win_message, info, mentions))
    else:
        lines.append(f"{mentions}\n{tr('You won **{prize}**!', prize=info.prize)}")
    dates = {w.claim_by for w in winners if w.claim_by is not None}
    if len(dates) == 1:
        end = when(next(iter(dates)))
        lines.append(
            "\n"
            + tr("🎁 Press the button to claim it. Your time ends {when}.", when=end)
        )
    elif dates:
        lines.append(
            "\n" + tr("🎁 Press the button to claim it before your time ends:")
        )
        lines += [
            f"- {w.mention} {when(w.claim_by)}"
            for w in winners
            if w.claim_by is not None
        ]
    if not replaced and not options.drop and info.entries > 1:
        lines.append(f"-# {_people(info.entries)}")
    row = (
        [button("claim", info.id, tr("Claim the prize"), "🎁", style=SUCCESS)]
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
    text = tr(
        "## 🎉 You won!\nYou won **{prize}** in **{server}**.",
        prize=info.prize,
        server=server,
    )
    if winner.claim_by is not None:
        text += "\n" + tr(
            "Go to the server and claim it. Your time ends {when}.",
            when=when(winner.claim_by),
        )
    url = info.url
    if info.announcement_id is not None:
        url = f"https://discord.com/channels/{info.guild_id}/{info.channel_id}/{info.announcement_id}"
    parts = card(text, info.options.color)
    if url is not None:
        label = tr("Claim the prize") if winner.claim_by is not None else tr("See it")
        parts.append(
            rcrd.ActionRow(
                [rcrd.Button(url=url, label=label, style=rcrd.ButtonStyle.LINK)]
            )
        )
    return parts


# -- answers to whoever enters


def entered(info: GiveawayInfo, tickets: int, odds: float, *, new: bool) -> Parts:
    title = tr("You are in, good luck!") if new else tr("You are already in")
    lines = [f"### {info.options.emoji} {title}"]
    if tickets > 1:
        lines.append(tr("You have **{n} tickets** thanks to your roles.", n=tickets))
    if odds == 1:
        lines.append(tr("For now, there are enough prizes for everyone who entered."))
    else:
        percent = "> 99%" if odds > 0.99 else f"{odds * 100:.2g}%"
        lines.append(
            tr(
                "With the people who entered so far, your chance is **{percent}**.",
                percent=percent,
            )
        )
    if info.options.claim:
        lines.append(tr("-# If you win, remember to claim the prize in time."))
    return [
        *card("\n".join(lines), info.options.color),
        rcrd.ActionRow([button("leave", info.id, tr("Leave the giveaway"), "🚪")]),
    ]


def rejected(checks: Sequence[Check]) -> Parts:
    def line(item: Check) -> str:
        detail = f" ({item.detail})" if item.detail else ""
        return f"{'✅' if item.ok else '❌'} {item.text}{detail}"

    lines = [tr("### You cannot enter yet")]
    lines += [line(item) for item in checks if item.always]
    if choices := [item for item in checks if not item.always]:
        lines += [tr("**One of these is enough:**"), *map(line, choices)]
    lines.append(tr("-# When you have what you need, press the button again."))
    return card("\n".join(lines), ERROR_COLOR)


def people(info: GiveawayInfo, rows: Sequence[tuple[int, int]], page: int) -> Parts:
    last = max(0, (info.entries - 1) // PEOPLE_SIZE)
    if not rows:
        return card(
            tr("Nobody has entered yet. You could be the first one!"),
            info.options.color,
        )
    start = page * PEOPLE_SIZE + 1
    lines = [f"### 👥 {_people(info.entries)}"]
    for number, (user_id, tickets) in enumerate(rows, start):
        extra = " · " + tr("{n} tickets", n=tickets) if tickets > 1 else ""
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
            detail = tr("ends {when}", when=when(info.ends_at))
        case Status.PAUSED:
            detail = tr(
                "time left: {time}", time=format_duration(info.paused_left or 0)
            )
        case Status.SCHEDULED:
            detail = tr("starts {when}", when=when(info.starts_at))
        case Status.ENDED | Status.CANCELLED:
            detail = when(info.ended_at)
        case _:
            detail = ""
    parts = [tr(_STATUS[info.status]), detail, f"<#{info.channel_id}>"]
    if info.entries:
        parts.append(_people(info.entries))
    return " · ".join(filter(None, parts))


def hub(found: Sequence[GiveawayInfo], page: int, notice: str | None = None) -> Parts:
    """Build the main panel: every giveaway of the server, and a button to create one."""
    last = max(0, (len(found) - 1) // PAGE_SIZE)
    page = min(max(page, 0), last)
    body: Parts = [rcrd.TextDisplay(tr("## 🎉 Giveaways"))]
    if not found:
        body.append(
            rcrd.TextDisplay(
                tr(
                    "There are none yet. **Build a giveaway** lets you choose everything, and see how it looks before anybody else does. **Quick start** only asks for the prize and the time."
                )
            )
        )
    for info in found[page * PAGE_SIZE : (page + 1) * PAGE_SIZE]:
        text = f"**{info.prize}**\n{_summary(info)}"
        if info.problem:
            text += f"\n⚠️ {tr_problem(info.problem)}"
        body.append(rcrd.Section([text], button("manage", info.id, tr("Manage"))))
    row = [
        button("new", "build", tr("Build a giveaway"), "🛠️", style=PRIMARY),
        button("new", "quick", tr("Quick start"), "⚡"),
        button("settings", 0, tr("Settings"), "⚙️"),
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
        lines.append(tr("Winners get {roles}.", roles=roles))
    lines.append(
        tr("Winners also get a direct message.")
        if options.dm
        else tr("Winners do not get a direct message.")
    )
    if options.win_message:
        lines.append(tr("There is a custom message for the winners."))
    if options.repeat:
        lines.append(tr("It repeats: {every}.", every=repeat_name(options.repeat)))
    if info.status in (Status.DRAFT, Status.SCHEDULED) and info.starts_at is not None:
        lines.append(tr("It starts {when}.", when=when(info.starts_at)))
    return "\n".join(f"-# {line}" for line in lines)


def editor(info: GiveawayInfo, notice: str | None = None) -> Parts:
    """Show the giveaway exactly as it will look, with buttons to change each part."""
    draft = info.status == Status.DRAFT
    title = tr("### Preview") if draft else tr("### Editing")
    hint = (
        tr(
            "Only you can see this. Change whatever you want, and start it when it is ready."
        )
        if draft
        else tr("Changes are applied right away.")
    )

    def edit(section: str, label: str, emoji: str) -> rcrd.Button:
        return button("edit", f"{info.id}:{section}", label, emoji)

    controls: Parts = [
        rcrd.TextDisplay(f"{_behind(info)}"),
        rcrd.ActionRow(
            [
                edit("prize", tr("Prize"), "🎁"),
                edit("time", tr("Time"), "⏰"),
                edit("look", tr("Look"), "🎨"),
            ]
        ),
        rcrd.ActionRow(
            [
                button("needs", info.id, tr("Requirements"), "✅"),
                edit("perks", tr("Extra tickets"), "🎟️"),
                edit("winners", tr("Winners"), "🏆"),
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
                        placeholder=tr("Channel of the giveaway"),
                        default_values=[
                            rcrd.SelectDefaultValue(info.channel_id, "channel")
                        ],
                    )
                ]
            )
        )
    if draft:
        start = tr("Schedule it") if info.starts_at is not None else tr("Start now")
        row = [
            button("launch", info.id, start, "🚀", style=SUCCESS),
            button("default", info.id, tr("Use as default"), "📌"),
            button("discard", info.id, tr("Discard"), "🗑️"),
        ]
    else:
        row = [button("manage", info.id, tr("Done"), "✔️", style=PRIMARY)]
    return [
        *(card(f"⚠️ {tr_problem(info.problem)}", ERROR_COLOR) if info.problem else []),
        *(card(notice, OK_COLOR) if notice else []),
        rcrd.TextDisplay(f"{title}\n-# {hint}"),
        giveaway_body(info),
        rcrd.Container(controls),
        rcrd.ActionRow(row),
    ]


def requirements(info: GiveawayInfo) -> Parts:
    """Build the panel where the requirements are added and removed, one by one."""
    options = info.options
    found = describe(options)
    title = tr("## ✅ Requirements")
    if not found:
        title += "\n" + tr("Everybody can enter. Add something below to change it.")
    elif options.bypass_roles:
        roles = ", ".join(f"<@&{role}>" for role in options.bypass_roles)
        title += "\n" + tr("-# {roles} can always enter.", roles=roles)
    body: Parts = [rcrd.TextDisplay(title)]
    choices, always = _split(options)
    for name, text in (choices | always).items():
        if choices and name == next(iter(always), None):
            body.append(rcrd.TextDisplay(tr("**Always needed:**")))
        remove = button("unneed", f"{info.id}:{name}", tr("Remove"), "🗑️")
        body.append(rcrd.Section([f"{REQUIREMENTS[name][0]} {text}"], remove))
    menu = rcrd.StringSelect(
        f"gw:need:{info.id}",
        [
            rcrd.SelectOption(
                tr(label),
                name,
                emoji=emoji,
                description=tr("Added. Choose it to change it")
                if name in found
                else tr(hint),
            )
            for name, (emoji, label, hint) in REQUIREMENTS.items()
        ],
        placeholder=tr("Add or change a requirement"),
    )
    parts: Parts = [
        rcrd.Container(body, accent_color=options.color),
        rcrd.ActionRow([menu]),
    ]
    if len(found.keys() & set(CHOICES)) > 1:
        parts.append(
            rcrd.ActionRow(
                [
                    button(
                        "match",
                        f"{info.id}:{value}",
                        label,
                        "🔘" if chosen else "⚪",
                        style=PRIMARY if chosen else SECONDARY,
                    )
                    for value, label, chosen in (
                        ("all", tr("All are needed"), not options.match_any),
                        ("any", tr("Any one is enough"), options.match_any),
                    )
                ]
            )
        )
    row = [button("edit", f"{info.id}:all", tr("Done"), "✔️", style=PRIMARY)]
    if found:
        row.append(button("edit", f"{info.id}:bypass", tr("Who can skip them?"), "⭐"))
    return [*parts, rcrd.ActionRow(row)]


def manage(
    info: GiveawayInfo, notice: str | None = None, *, confirm: str | None = None
) -> Parts:
    """Build the panel of one giveaway, with what can be done now."""
    lines = [f"## {info.prize}", _summary(info)]
    if info.problem:
        lines.append(f"⚠️ {tr_problem(info.problem)}")
    current = info.current
    if current:
        lines.append(f"🏆 {_winner_list(current)}")
    if any(w.status == WinnerStatus.PENDING for w in current):
        lines.append(tr("-# ⏳ has not claimed the prize yet · ✅ already did"))
    row: list[rcrd.Button] = []
    more: list[rcrd.Button] = [
        button("hub", 0, tr("All giveaways"), "↩️"),
        button("manage", info.id, None, "🔄"),
        *_link(info),
    ]

    def do(
        action: str, label: str, emoji: str, style: rcrd.ButtonStyle = SECONDARY
    ) -> rcrd.Button:
        return button("do", f"{info.id}:{action}", label, emoji, style=style)

    if confirm is not None:
        question, label = {
            "end": (tr("Choose the winners now?"), tr("Yes, choose them")),
            "cancel": (tr("Cancel it without any winner?"), tr("Yes, cancel it")),
            "delete": (
                tr("Delete it from the list? This cannot be undone."),
                tr("Yes, delete it"),
            ),
        }[confirm]
        lines.append(f"\n**{question}**")
        row = [
            do(f"{confirm}!", label, "✔️", DANGER),
            button("manage", info.id, tr("Go back"), "↩️"),
        ]
        more = []
    else:
        edit = button("edit", f"{info.id}:all", tr("Edit"), "✏️")
        match info.status:
            case Status.RUNNING:
                row = [
                    do("end", tr("End now"), "🏁", PRIMARY),
                    do("pause", tr("Pause"), "⏸️"),
                    edit,
                    do("cancel", tr("Cancel"), "🚫"),
                ]
            case Status.PAUSED:
                row = [
                    do("resume", tr("Resume"), "▶️", SUCCESS),
                    do("end", tr("End now"), "🏁"),
                    edit,
                    do("cancel", tr("Cancel"), "🚫"),
                ]
            case Status.SCHEDULED:
                row = [
                    do("start", tr("Start now"), "🚀", SUCCESS),
                    edit,
                    do("cancel", tr("Cancel"), "🚫"),
                ]
            case Status.ENDED:
                if current:
                    row.append(do("reroll", tr("Change winners"), "🎲", PRIMARY))
                row += [
                    do("copy", tr("Do it again"), "🔁"),
                    do("delete", tr("Delete"), "🗑️"),
                ]
            case Status.CANCELLED:
                row = [
                    do("copy", tr("Do it again"), "🔁", PRIMARY),
                    do("delete", tr("Delete"), "🗑️"),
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
        names = tr("{names} and {n} more", names=names, n=len(blocked) - 50)
    defaults = (
        tr("New giveaways start with the settings you saved with **Use as default**.")
        if has_defaults
        else tr(
            "To save the settings of a giveaway for the next ones, press **Use as default** while you build it."
        )
    )
    return [
        *(card(notice, OK_COLOR) if notice else []),
        rcrd.Container(
            [
                rcrd.TextDisplay(tr("## ⚙️ Settings")),
                rcrd.TextDisplay(
                    tr(
                        "**Giveaway managers**\nThey can create and manage giveaways without the Manage Server permission."
                    )
                ),
                rcrd.ActionRow(
                    [
                        rcrd.RoleSelect(
                            "gw:managers",
                            placeholder=tr("Choose roles"),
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
                    tr("**Blocked members**\nThey cannot enter or win.")
                    + " "
                    + (names or tr("There are none."))
                ),
                rcrd.ActionRow(
                    [
                        rcrd.UserSelect(
                            "gw:blocked",
                            placeholder=tr("Choose who to block or unblock"),
                            max_values=10,
                        )
                    ]
                ),
                rcrd.TextDisplay(f"{tr('**Default settings**')}\n{defaults}"),
            ],
            accent_color=0xD69660,
        ),
        rcrd.ActionRow(
            [
                button("hub", 0, tr("All giveaways"), "↩️"),
                *(
                    [button("reset", 0, tr("Forget the default settings"), "🧹")]
                    if has_defaults
                    else []
                ),
            ]
        ),
    ]

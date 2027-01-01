"""
PikiBot Noncommercial License 1.1.0

(c) Copyright 2026-present, DA-344
"""

# What people see. Custom IDs have everything the listeners in ``bundles`` need, so buttons never expire.
from __future__ import annotations

import re
import zlib
from collections.abc import Sequence
from datetime import datetime
from typing import Any

import msgspec
import rcrd

from .i18n import N_, tr
from .options import MAX_SUBJECT, Options, Priority
from .store import DepartmentInfo, PanelInfo, Status, TicketInfo

type Parts = list[rcrd.MessageComponent]

COMPONENTS_V2 = rcrd.MessageFlags.IS_COMPONENTS_V2
NO_PINGS: dict[str, Any] = {"parse": []}
COLOR = 0x5865F2
ERROR_COLOR = 0xD83C3E
OK_COLOR = 0x2DC770
PRIMARY = rcrd.ButtonStyle.PRIMARY
SECONDARY = rcrd.ButtonStyle.SECONDARY
SUCCESS = rcrd.ButtonStyle.SUCCESS
DANGER = rcrd.ButtonStyle.DANGER
MAX_REPLY = 1800
"""How long an answer from the dashboard can be, so that it always fits in a message."""

STATUS = {
    Status.OPEN: ("🟢", N_("Open")),
    Status.IN_PROGRESS: ("🔵", N_("In progress")),
    Status.WAITING_REQUESTER: ("🟡", N_("Waiting for the requester")),
    Status.WAITING_SUPPORT: ("🟠", N_("Waiting for support")),
    Status.ESCALATED: ("🔴", N_("Escalated")),
    Status.RESOLVED: ("✅", N_("Resolved")),
    Status.CLOSED: ("🔒", N_("Closed")),
}
PRIORITY = {
    Priority.LOW: ("⬇️", N_("Low")),
    Priority.NORMAL: ("➖", N_("Normal")),
    Priority.HIGH: ("⬆️", N_("High")),
    Priority.URGENT: ("🚨", N_("Urgent")),
}
_PRIORITY_OPTIONS = {
    Priority.LOW: N_("Low priority"),
    Priority.NORMAL: N_("Normal priority"),
    Priority.HIGH: N_("High priority"),
    Priority.URGENT: N_("Urgent priority"),
}
_STATUS_COLOR = {
    Status.OPEN: OK_COLOR,
    Status.IN_PROGRESS: COLOR,
    Status.WAITING_REQUESTER: 0xF7D154,
    Status.WAITING_SUPPORT: 0xF2A33A,
    Status.ESCALATED: ERROR_COLOR,
}
_MARKDOWN = re.compile(r"([\\*_~`|>#\[\]()<@:-])")


def escape(text: str) -> str:
    """Write a name or a title as it is, without formatting or mentions."""
    return _MARKDOWN.sub(r"\\\1", " ".join(text.split()))


def when(value: datetime | None, style: str = "R") -> str:
    return f"<t:{int(value.timestamp())}:{style}>" if value is not None else "—"


def button(
    action: str,
    value: object,
    label: str | None,
    emoji: str | None = None,
    *,
    style: rcrd.ButtonStyle = SECONDARY,
) -> rcrd.Button:
    return rcrd.Button(
        custom_id=f"sd:{action}:{value}", label=label, emoji=emoji, style=style
    )


def link(url: str, label: str) -> rcrd.Button:
    return rcrd.Button(url=url, label=label, style=rcrd.ButtonStyle.LINK)


def card(text: str, color: int | None = None) -> Parts:
    return [rcrd.Container([rcrd.TextDisplay(text[:3900])], accent_color=color)]


# -- opening a ticket


def _choices(departments: Sequence[DepartmentInfo], menu: bool) -> Parts:
    if menu:
        return [
            rcrd.ActionRow(
                [
                    rcrd.StringSelect(
                        "sd:menu",
                        [
                            rcrd.SelectOption(
                                item.name,
                                str(item.id),
                                description=item.description or None,
                                emoji=item.emoji or None,
                            )
                            for item in departments
                        ],
                        placeholder=tr("What do you need help with?"),
                    )
                ]
            )
        ]
    buttons = [
        button("open", item.id, item.name, item.emoji or "🎫", style=PRIMARY)
        for item in departments
    ]
    return [
        rcrd.ActionRow(buttons[start : start + 5])
        for start in range(0, len(buttons), 5)
    ]


def panel_message(panel: PanelInfo, departments: Sequence[DepartmentInfo]) -> Parts:
    """The message where people open tickets."""
    text = f"## {panel.title}\n{panel.description}".rstrip()
    about = [
        f"{item.label.replace(item.name, f'**{item.name}**')}: {item.description}"
        for item in departments
        if item.description
    ]
    parts: list[Any] = [rcrd.TextDisplay(text)]
    # A menu already shows them.
    if about and not panel.menu:
        parts += [rcrd.Separator(), rcrd.TextDisplay("\n".join(about))]
    parts += _choices(departments, panel.menu)
    return [rcrd.Container(parts, accent_color=panel.color)]


def form_version(options: Options) -> str:
    """Changes when the questions do, as the answers of an old form would not match them."""
    return f"{zlib.crc32(msgspec.json.encode(options.fields)):08x}"


def form(department: DepartmentInfo) -> tuple[str, str, list[Any]]:
    """The custom ID, the title and the fields of the form of a department."""
    fields: list[Any] = [
        rcrd.Label(
            tr("Subject"),
            rcrd.TextInput("subject", min_length=3, max_length=MAX_SUBJECT),
            description=tr("What it is about, in a few words"),
        )
    ]
    for index, item in enumerate(department.options.fields):
        if not item.is_usable:
            continue
        custom_id = f"f{index}"
        if item.is_choice:
            several = item.kind == "choices"
            component: Any = rcrd.StringSelect(
                custom_id,
                [rcrd.SelectOption(option, option) for option in item.options],
                required=item.required,
                min_values=1 if item.required else 0,
                max_values=len(item.options) if several else 1,
            )
        else:
            component = rcrd.TextInput(
                custom_id,
                style=rcrd.TextInputStyle.PARAGRAPH
                if item.kind == "long"
                else rcrd.TextInputStyle.SHORT,
                min_length=item.min_length or None,
                max_length=item.max_length,
                required=item.required,
            )
        fields.append(
            rcrd.Label(item.label, component, description=item.description or None)
        )
    custom_id = f"sd:form:{department.id}:{form_version(department.options)}"
    return custom_id, department.name[:45], fields


def opened(info: TicketInfo) -> Parts:
    parts = card(
        tr(
            "## 🎫 Ticket {ticket}\nYour private conversation with the team is ready: {channel}",
            ticket=info.tag,
            channel=f"<#{info.thread_id}>",
        ),
        OK_COLOR,
    )
    if info.url:
        parts.append(rcrd.ActionRow([link(info.url, tr("Go to the ticket"))]))
    return parts


def home(
    departments: Sequence[DepartmentInfo], tickets: Sequence[TicketInfo] | None
) -> Parts:
    """Where people open tickets, and find the ones they already have."""
    text = "## 🎫 " + tr("Support")
    if departments:
        text += "\n" + tr(
            "Choose what you need help with. Only you and the team will see it."
        )
    else:
        text += "\n" + tr(
            "There is nothing to open tickets for yet. It is set up in the dashboard."
        )
    parts: list[Any] = [rcrd.TextDisplay(text)]
    if departments:
        parts += _choices(departments[:25], len(departments) > 5)
    if tickets:
        parts += [rcrd.Separator(), rcrd.TextDisplay(tr("### Your tickets"))]
        for info in tickets:
            emoji, name = STATUS[info.status]
            line = f"{emoji} **{info.tag}** {escape(info.subject)}\n-# {tr(name)} · {when(info.active_at)}"
            if info.status == Status.CLOSED:
                accessory: Any = button("reopen", info.id, tr("Reopen"), "🔓")
            elif info.url:
                accessory = link(info.url, tr("View"))
            else:
                parts.append(rcrd.TextDisplay(line))
                continue
            parts.append(rcrd.Section([rcrd.TextDisplay(line)], accessory))
    return [rcrd.Container(parts, accent_color=COLOR)]


# -- the ticket


def header(info: TicketInfo) -> Parts:
    """The first message of a thread, with its state and what can be done."""
    department = info.department
    status, priority = STATUS[info.status], PRIORITY[info.priority]
    lines = [
        f"## 🎫 {info.tag} · {escape(info.subject)}",
        tr(
            "👤 {user} · opened {when}",
            user=f"<@{info.requester_id}>",
            when=when(info.created_at),
        ),
        f"{status[0]} **{tr(status[1])}** · {priority[0]} {tr(priority[1])}",
        f"📂 {escape(department.name) if department else tr('No department')} · 🙋 "
        + (f"<@{info.assignee_id}>" if info.assignee_id else tr("Nobody yet")),
    ]
    if info.participants:
        people = " ".join(f"<@{user_id}>" for user_id in info.participants)
        lines.append(f"👥 {people}")
    parts: list[Any] = [rcrd.TextDisplay("\n".join(lines))]
    if info.answers:
        answers = "\n".join(
            f"**{escape(question)}**\n{answer}" for question, answer in info.answers
        )
        # The whole message can have 4000 characters.
        room = 3950 - sum(map(len, lines)) - len(lines)
        welcome = department.options.welcome if department else ""
        room -= len(welcome) + 200
        if len(answers) > room:
            answers = (
                answers[: room - 40] + "…\n-# " + tr("The rest is in the dashboard.")
            )
        parts += [rcrd.Separator(), rcrd.TextDisplay(answers)]
    if info.status != Status.CLOSED and department and department.options.welcome:
        parts += [rcrd.Separator(), rcrd.TextDisplay(department.options.welcome)]
    container = rcrd.Container(parts, accent_color=_STATUS_COLOR.get(info.status))
    if info.status == Status.CLOSED:
        return [container]
    buttons = []
    if info.assignee_id is None:
        buttons.append(button("claim", info.id, tr("Claim"), "🙋", style=PRIMARY))
    if info.status == Status.RESOLVED:
        buttons.append(button("unsolved", info.id, tr("It is not solved"), "↩️"))
    else:
        buttons.append(button("resolve", info.id, tr("Resolve"), "✅", style=SUCCESS))
    buttons += [
        button("close", info.id, tr("Close"), "🔒"),
        button("manage", info.id, tr("Manage"), "⚙️"),
    ]
    return [
        container,
        rcrd.ActionRow(buttons),
        rcrd.TextDisplay(
            "-# "
            + tr(
                "Only the people of this thread, and whoever can manage the threads of this server, can read it. The team also sees it in the dashboard."
            )
        ),
    ]


def solved(info: TicketInfo) -> Parts:
    return [
        *card(
            tr(
                "✅ {user}, this ticket was marked as **resolved**. If you still need help, write here.",
                user=f"<@{info.requester_id}>",
            ),
            OK_COLOR,
        ),
        rcrd.ActionRow(
            [
                button("unsolved", info.id, tr("It is not solved"), "↩️"),
                button("close", info.id, tr("Close"), "🔒"),
            ]
        ),
    ]


def closed() -> Parts:
    return card(tr("🔒 This ticket is **closed**. Use `/ticket open` to reopen it."))


def confirm_close(info: TicketInfo) -> Parts:
    return [
        *card(
            tr(
                "## Close {ticket}?\nNobody will be able to write in this thread until it is reopened.",
                ticket=info.tag,
            )
        ),
        rcrd.ActionRow(
            [button("closing", info.id, tr("Close the ticket"), "🔒", style=DANGER)]
        ),
    ]


def manage(
    info: TicketInfo, departments: Sequence[DepartmentInfo], notice: str | None = None
) -> Parts:
    """What the team can change. Only whoever opens it can see it."""
    text = f"## ⚙️ {info.tag} · {escape(info.subject)}"
    if notice:
        text += f"\n{notice}"
    if info.status == Status.CLOSED:
        return [
            *card(text),
            rcrd.ActionRow(
                [button("reopen", info.id, tr("Reopen"), "🔓", style=PRIMARY)]
            ),
        ]
    states = [
        rcrd.SelectOption(tr(name), status, emoji=emoji, default=status == info.status)
        for status, (emoji, name) in STATUS.items()
        if status != Status.CLOSED
    ]
    priorities = [
        rcrd.SelectOption(
            tr(name), item, emoji=PRIORITY[item][0], default=item == info.priority
        )
        for item, name in _PRIORITY_OPTIONS.items()
    ]
    rows: list[Any] = [
        rcrd.TextDisplay(text),
        rcrd.ActionRow([rcrd.StringSelect(f"sd:status:{info.id}", states)]),
        rcrd.ActionRow([rcrd.StringSelect(f"sd:priority:{info.id}", priorities)]),
        rcrd.TextDisplay(tr("**Assigned to**")),
        rcrd.ActionRow(
            [
                rcrd.UserSelect(
                    f"sd:assign:{info.id}",
                    placeholder=tr("Nobody"),
                    min_values=0,
                    max_values=1,
                    default_values=[rcrd.SelectDefaultValue(info.assignee_id, "user")]
                    if info.assignee_id
                    else None,
                )
            ]
        ),
    ]
    others = [item for item in departments if item.enabled][:25]
    if len(others) > 1 or (others and info.department_id is None):
        rows += [
            rcrd.TextDisplay(tr("**Department**")),
            rcrd.ActionRow(
                [
                    rcrd.StringSelect(
                        f"sd:transfer:{info.id}",
                        [
                            rcrd.SelectOption(
                                item.name,
                                str(item.id),
                                emoji=item.emoji or None,
                                default=item.id == info.department_id,
                            )
                            for item in others
                        ],
                        placeholder=tr("Move it to another one"),
                    )
                ]
            ),
        ]
    rows += [
        rcrd.TextDisplay(tr("**Add or remove someone else**")),
        rcrd.ActionRow(
            [rcrd.UserSelect(f"sd:people:{info.id}", placeholder=tr("Choose someone"))]
        ),
    ]
    return [rcrd.Container(rows, accent_color=_STATUS_COLOR.get(info.status))]


def team(
    departments: Sequence[DepartmentInfo],
    chosen: DepartmentInfo | None,
    notice: str | None = None,
) -> Parts:
    """Choose the people of a department who do not need a role."""
    rows: list[Any] = [
        rcrd.TextDisplay(
            "## 👥 "
            + tr("The support team")
            + "\n"
            + (
                notice
                or tr(
                    "The roles of each department are chosen in the dashboard. Here you can add people without them."
                )
            )
        )
    ]
    if len(departments) > 1 or chosen is None:
        rows.append(
            rcrd.ActionRow(
                [
                    rcrd.StringSelect(
                        "sd:team",
                        [
                            rcrd.SelectOption(
                                item.name,
                                str(item.id),
                                emoji=item.emoji or None,
                                default=chosen is not None and item.id == chosen.id,
                            )
                            for item in departments[:25]
                        ],
                        placeholder=tr("Choose a department"),
                    )
                ]
            )
        )
    if chosen is not None:
        roles = " ".join(f"<@&{role}>" for role in sorted(chosen.agent_roles))
        rows += [
            rcrd.TextDisplay(f"**{escape(chosen.name)}**: {roles or tr('no roles')}"),
            rcrd.ActionRow(
                [
                    rcrd.UserSelect(
                        f"sd:members:{chosen.id}",
                        placeholder=tr("Nobody without a role"),
                        min_values=0,
                        max_values=25,
                        default_values=[
                            rcrd.SelectDefaultValue(user_id, "user")
                            for user_id in sorted(chosen.agent_users)[:25]
                        ],
                    )
                ]
            ),
        ]
    return [rcrd.Container(rows, accent_color=COLOR)]


# -- for the team

NOTICES = {
    "new": N_("🎫 New ticket"),
    "escalated": N_("🔴 Escalated"),
    "urgent": N_("🚨 Urgent"),
    "response": N_("⏰ Nobody has answered in time"),
    "resolution": N_("⏰ Not solved in time"),
    "closed": N_("🔒 Closed"),
}


def notice(info: TicketInfo, kind: str, role_id: int = 0) -> Parts:
    ping = f"\n<@&{role_id}>" if role_id else ""
    assigned = f" · 🙋 {escape(info.assignee_name)}" if info.assignee_name else ""
    parts: Parts = card(
        f"### {tr(NOTICES[kind])} · {info.tag}\n{escape(info.subject)}\n"
        f"-# 📂 {escape(info.department.name) if info.department else ''} · 👤 {escape(info.requester_name)}{assigned}{ping}",
        ERROR_COLOR if kind not in ("new", "closed") else COLOR,
    )
    if info.url and kind != "closed":
        parts.append(
            rcrd.ActionRow(
                [
                    button("join", info.id, tr("Join"), "🙋", style=PRIMARY),
                    link(info.url, tr("Go to the ticket")),
                ]
            )
        )
    return parts


def reply(name: str, content: str) -> str:
    """An answer written in the dashboard. It says who wrote it, as PikiBot sends it."""
    return f"💬 **{escape(name)}** · {tr('Support')}\n{content}"

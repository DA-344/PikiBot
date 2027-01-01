"""
PikiBot Noncommercial License 1.1.0

(c) Copyright 2026-present, DA-344
"""

from __future__ import annotations

from typing import Any

import rcrd
from rcrd.commands import UsageError

from PikiBot.API import Context, Database, PikiBundle, explain_error, group

from ..core import store, views
from ..core.errors import SupportError
from ..core.i18n import N_, tr
from ..core.options import MAX_SUBJECT
from ..core.runtime import SupportDesk
from ..core.store import Actor, DepartmentInfo, Status, TicketInfo
from .base import answered, respond_error, show, tell

__all__ = ("TicketBundle",)

_OWN_TICKETS = 5


def _place(source: Context | rcrd.Interaction) -> tuple[int, rcrd.Member]:
    if source.guild_id is None or source.member is None:
        raise SupportError(N_("Tickets only work in servers."))
    if not Database.is_initialized():
        raise SupportError(
            N_("The database is not available yet. Try again in a few seconds.")
        )
    return source.guild_id, source.member


def _answers(department: DepartmentInfo, values: dict[str, Any]) -> list[list[str]]:
    """Read the answers of a form. Discord checks them too, but only in its app."""
    answers = []
    for index, field in enumerate(department.options.fields):
        if not field.is_usable:
            continue
        value = values.get(f"f{index}")
        chosen = (
            [value] if isinstance(value, str) else [str(item) for item in value or []]
        )
        chosen = [item.strip() for item in chosen if item.strip()]
        if not chosen:
            if field.required:
                raise SupportError(N_("Answer “{question}”."), question=field.label)
            continue
        if field.is_choice:
            if not {*chosen} <= {*field.options} or (
                field.kind == "choice" and len(chosen) > 1
            ):
                raise SupportError(
                    N_("Choose one of the answers of “{question}”."),
                    question=field.label,
                )
        elif not field.min_length <= len(chosen[0]) <= field.max_length:
            raise SupportError(
                N_(
                    "The answer to “{question}” needs between {minimum} and {maximum} characters."
                ),
                question=field.label,
                minimum=field.min_length,
                maximum=field.max_length,
            )
        answers.append([field.label, ", ".join(chosen)])
    return answers


class TicketBundle(
    PikiBundle, name="Support", contexts=[rcrd.InteractionContextType.GUILD]
):
    """Open tickets, and manage them from their thread."""

    def __init__(self, desk: SupportDesk) -> None:
        self.desk = desk

    @rcrd.error_handler
    async def on_command_error(self, ctx: Any, error: Exception) -> None:
        if isinstance(error, (UsageError, SupportError)):
            text = (
                error.translated()
                if isinstance(error, SupportError)
                else explain_error(error, ctx)
            )
            await ctx.respond(
                components=views.card(f"❌ {text}", views.ERROR_COLOR),
                flags=views.COMPONENTS_V2,
                allowed_mentions=views.NO_PINGS,
                ephemeral=True,
            )
            return
        raise error

    # -- commands

    async def _reply(self, ctx: Context, parts: views.Parts) -> None:
        await ctx.respond(
            components=parts,
            flags=views.COMPONENTS_V2,
            allowed_mentions=views.NO_PINGS,
            ephemeral=True,
        )

    async def _here(self, ctx: Context) -> tuple[TicketInfo, Actor]:
        """The ticket of the thread where a command is used."""
        guild_id, member = _place(ctx)
        ticket_id = self.desk.ticket_of(ctx.channel_id or 0)
        if ticket_id is None:
            raise SupportError(N_("Use this inside the thread of an open ticket."))
        info = await store.get(ticket_id, guild_id)
        return info, await self.desk.actor(guild_id, member)

    @group("ticket", "Get help from the team of this server", fallback="open")
    async def ticket(self, ctx: Context) -> None:
        """Open a ticket, or find the ones you already have."""
        guild_id, member = _place(ctx)
        await ctx.defer(ephemeral=True)
        departments = [
            item for item in await store.departments(guild_id) if item.enabled
        ]
        # Everybody could see them in the answer to a normal message.
        tickets = None
        if ctx.interaction is not None:
            tickets = await store.of_requester(guild_id, member.id, _OWN_TICKETS)
        await self._reply(ctx, views.home(departments, tickets))

    @ticket.duet(name="manage")
    async def manage_command(self, ctx: Context) -> None:
        """Change the status, the priority or the agent of this ticket."""
        await ctx.defer(ephemeral=True)
        info, actor = await self._here(ctx)
        if not actor.is_staff(info.department_id):
            raise SupportError(N_("Only the support team can do this."))
        await self._reply(
            ctx, views.manage(info, await store.departments(info.guild_id))
        )

    @ticket.duet(name="close")
    async def close_command(self, ctx: Context) -> None:
        """Close this ticket."""
        await ctx.defer(ephemeral=True)
        info, actor = await self._here(ctx)
        await self.desk.perform(
            actor, info.id, info.guild_id, "status", {"status": Status.CLOSED}
        )
        await self._reply(
            ctx, views.card(tr("🔒 {ticket} is closed.", ticket=info.tag))
        )

    @ticket.duet(name="add")
    async def add_command(self, ctx: Context, member: rcrd.Member) -> None:
        """Add someone to this ticket.

        Parameters
        ----------
        member:
            Who will be able to read it and write in it
        """
        await self._people(
            ctx, "add", member.id, tr("✅ {user} can see it now.", user=member.mention)
        )

    @ticket.duet(name="remove")
    async def remove_command(self, ctx: Context, member: rcrd.Member) -> None:
        """Remove someone who was added to this ticket.

        Parameters
        ----------
        member:
            Who will not see it anymore
        """
        await self._people(
            ctx,
            "remove",
            member.id,
            tr("✅ {user} cannot see it anymore.", user=member.mention),
        )

    # -- the team

    async def _manager_place(
        self, source: Context | rcrd.Interaction
    ) -> tuple[int, list[DepartmentInfo]]:
        guild_id, member = _place(source)
        if not (await self.desk.actor(guild_id, member)).manager:
            raise SupportError(N_("You need the Manage Server permission to do this."))
        departments = await store.departments(guild_id)
        if not departments:
            raise SupportError(N_("Create a department in the dashboard first."))
        return guild_id, departments

    @ticket.duet(name="team")
    async def team_command(self, ctx: Context) -> None:
        """Choose who is in the support team without needing a role."""
        await ctx.defer(ephemeral=True)
        _, departments = await self._manager_place(ctx)
        chosen = departments[0] if len(departments) == 1 else None
        await self._reply(ctx, views.team(departments, chosen))

    @rcrd.component_listener("sd:team")
    @answered
    async def choose_team(self, interaction: rcrd.Interaction) -> None:
        _, departments = await self._manager_place(interaction)
        wanted = interaction.values[0]
        chosen = next((item for item in departments if str(item.id) == wanted), None)
        await show(interaction, views.team(departments, chosen))

    @rcrd.component_listener("sd:members:{department_id}")
    @answered
    async def set_team(self, interaction: rcrd.Interaction, department_id: int) -> None:
        guild_id, _ = await self._manager_place(interaction)
        chosen = await store.set_team(
            department_id, guild_id, {int(value) for value in interaction.values}
        )
        self.desk.wake(reload=True)
        departments = await store.departments(guild_id)
        await show(interaction, views.team(departments, chosen, tr("✅ Saved.")))

    async def _people(self, ctx: Context, kind: str, user_id: int, text: str) -> None:
        await ctx.defer(ephemeral=True)
        info, actor = await self._here(ctx)
        await self.desk.perform(actor, info.id, info.guild_id, kind, {"user": user_id})
        await self._reply(ctx, views.card(text, views.OK_COLOR))

    # -- opening

    async def _department(self, guild_id: int, department_id: int) -> DepartmentInfo:
        for item in await store.departments(guild_id):
            if item.id == department_id:
                return item
        raise SupportError(N_("You cannot open tickets for this anymore."))

    async def _ask(self, interaction: rcrd.Interaction, department_id: int) -> None:
        """Show the form. A form has to be the first answer, so this cannot be deferred."""
        try:
            guild_id, member = _place(interaction)
            department = await self._department(guild_id, department_id)
            await self.desk.check(department, member)
            custom_id, title, fields = views.form(department)
            await interaction.send_modal(custom_id, title, fields)
        except Exception as error:
            await respond_error(interaction, error, deferred=False)

    @rcrd.component_listener("sd:open:{department_id}")
    async def open(self, interaction: rcrd.Interaction, department_id: int) -> None:
        await self._ask(interaction, department_id)

    @rcrd.component_listener("sd:menu")
    async def open_menu(self, interaction: rcrd.Interaction) -> None:
        await self._ask(interaction, int(interaction.values[0]))

    @rcrd.modal_listener("sd:form:{department_id}:{version}")
    @answered
    async def on_form(
        self, interaction: rcrd.Interaction, department_id: int, version: str
    ) -> None:
        guild_id, member = _place(interaction)
        department = await self._department(guild_id, department_id)
        if version != views.form_version(department.options):
            raise SupportError(
                N_(
                    "The questions have just changed. Open the ticket again to see the new ones."
                )
            )
        values = interaction.modal_values
        subject = " ".join(str(values.get("subject") or "").split())
        if not 3 <= len(subject) <= MAX_SUBJECT:
            raise SupportError(
                N_("The subject needs between {minimum} and {maximum} characters."),
                minimum=3,
                maximum=MAX_SUBJECT,
            )
        info = await self.desk.open(
            department, member, interaction.id, subject, _answers(department, values)
        )
        await tell(interaction, views.opened(info))

    # -- the buttons of a ticket

    async def _do(
        self,
        interaction: rcrd.Interaction,
        ticket_id: int,
        kind: str,
        data: dict[str, Any] | None = None,
    ) -> TicketInfo:
        guild_id, member = _place(interaction)
        # The permissions are the ones of now, not the ones of when the button was sent.
        actor = await self.desk.actor(guild_id, member)
        return await self.desk.perform(actor, ticket_id, guild_id, kind, data or {})

    @rcrd.component_listener("sd:claim:{ticket_id}")
    @answered
    async def claim(self, interaction: rcrd.Interaction, ticket_id: int) -> None:
        info = await self._do(interaction, ticket_id, "claim")
        await tell(
            interaction,
            views.card(
                tr("🙋 {ticket} is yours now.", ticket=info.tag), views.OK_COLOR
            ),
        )

    @rcrd.component_listener("sd:join:{ticket_id}")
    @answered
    async def join(self, interaction: rcrd.Interaction, ticket_id: int) -> None:
        info = await self._do(interaction, ticket_id, "join")
        await tell(
            interaction,
            views.card(
                tr("✅ You are in {channel}.", channel=f"<#{info.thread_id}>"),
                views.OK_COLOR,
            ),
        )

    @rcrd.component_listener("sd:resolve:{ticket_id}")
    @answered
    async def resolve(self, interaction: rcrd.Interaction, ticket_id: int) -> None:
        info = await self._do(
            interaction, ticket_id, "status", {"status": Status.RESOLVED}
        )
        await tell(
            interaction,
            views.card(tr("✅ {ticket} is resolved.", ticket=info.tag), views.OK_COLOR),
        )

    @rcrd.component_listener("sd:unsolved:{ticket_id}")
    @answered
    async def unsolved(self, interaction: rcrd.Interaction, ticket_id: int) -> None:
        await self._do(
            interaction, ticket_id, "status", {"status": Status.WAITING_SUPPORT}
        )
        await tell(
            interaction,
            views.card(tr("↩️ The team will look at it again. Tell them more here.")),
        )

    @rcrd.component_listener("sd:reopen:{ticket_id}")
    @answered
    async def reopen(self, interaction: rcrd.Interaction, ticket_id: int) -> None:
        info = await self._do(
            interaction, ticket_id, "status", {"status": Status.WAITING_SUPPORT}
        )
        place = f": <#{info.thread_id}>" if info.thread_id else ""
        await show(
            interaction,
            views.card(
                tr("🔓 {ticket} is open again", ticket=info.tag) + place, views.OK_COLOR
            ),
        )

    @rcrd.component_listener("sd:close:{ticket_id}")
    @answered
    async def close(self, interaction: rcrd.Interaction, ticket_id: int) -> None:
        guild_id, member = _place(interaction)
        info = await store.get(ticket_id, guild_id)
        actor = await self.desk.actor(guild_id, member)
        if not actor.is_staff(info.department_id) and actor.id != info.requester_id:
            raise SupportError(N_("Only the support team can do this."))
        await tell(interaction, views.confirm_close(info))

    @rcrd.component_listener("sd:closing:{ticket_id}")
    @answered
    async def closing(self, interaction: rcrd.Interaction, ticket_id: int) -> None:
        info = await self._do(
            interaction, ticket_id, "status", {"status": Status.CLOSED}
        )
        await show(
            interaction, views.card(tr("🔒 {ticket} is closed.", ticket=info.tag))
        )

    # -- the panel of the team

    async def _panel(
        self, interaction: rcrd.Interaction, info: TicketInfo, notice: str | None = None
    ) -> None:
        departments = await store.departments(info.guild_id)
        await show(interaction, views.manage(info, departments, notice))

    @rcrd.component_listener("sd:manage:{ticket_id}")
    @answered
    async def manage(self, interaction: rcrd.Interaction, ticket_id: int) -> None:
        guild_id, member = _place(interaction)
        info = await store.get(ticket_id, guild_id)
        actor = await self.desk.actor(guild_id, member)
        if not actor.is_staff(info.department_id):
            raise SupportError(N_("Only the support team can do this."))
        await self._panel(interaction, info)

    @rcrd.component_listener("sd:status:{ticket_id}")
    @answered
    async def set_status(self, interaction: rcrd.Interaction, ticket_id: int) -> None:
        data = {"status": interaction.values[0]}
        info = await self._do(interaction, ticket_id, "status", data)
        await self._panel(interaction, info, tr("✅ Saved."))

    @rcrd.component_listener("sd:priority:{ticket_id}")
    @answered
    async def set_priority(self, interaction: rcrd.Interaction, ticket_id: int) -> None:
        data = {"priority": interaction.values[0]}
        info = await self._do(interaction, ticket_id, "priority", data)
        await self._panel(interaction, info, tr("✅ Saved."))

    @rcrd.component_listener("sd:assign:{ticket_id}")
    @answered
    async def set_agent(self, interaction: rcrd.Interaction, ticket_id: int) -> None:
        data = {"user": interaction.values[0] if interaction.values else None}
        info = await self._do(interaction, ticket_id, "assign", data)
        await self._panel(interaction, info, tr("✅ Saved."))

    @rcrd.component_listener("sd:transfer:{ticket_id}")
    @answered
    async def transfer(self, interaction: rcrd.Interaction, ticket_id: int) -> None:
        data = {"department": interaction.values[0]}
        info = await self._do(interaction, ticket_id, "transfer", data)
        await self._panel(interaction, info, tr("✅ Moved."))

    @rcrd.component_listener("sd:people:{ticket_id}")
    @answered
    async def people(self, interaction: rcrd.Interaction, ticket_id: int) -> None:
        guild_id, _ = _place(interaction)
        user_id = int(interaction.values[0])
        before = await store.get(ticket_id, guild_id)
        kind = "remove" if user_id in before.participants else "add"
        info = await self._do(interaction, ticket_id, kind, {"user": user_id})
        text = (
            N_("✅ {user} can see it now.")
            if kind == "add"
            else N_("✅ {user} cannot see it anymore.")
        )
        await self._panel(interaction, info, tr(text, user=f"<@{user_id}>"))

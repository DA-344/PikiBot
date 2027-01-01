"""Management commands and event listeners for Advanced Automations."""

from __future__ import annotations

from typing import Any

import rcrd
from rcrd.commands import UsageError

from PikiBot.API import (
    AutomationEvent,
    Database,
    PikiBundle,
    PikiGroup,
    explain_error,
    ignores_switch,
)

from ..core import store
from ..core.i18n import tr
from ..core.runtime import Automations
from ..skrix.runtime import (
    MAX_NAME,
    MAX_SOURCE_BYTES,
    Event,
    SkrixError,
    compile_rule,
    run_rule,
)

_MANAGE_GUILD = rcrd.Permissions.MANAGE_GUILD
_NO_MENTIONS = {"parse": []}


def _name(value: str) -> str:
    name = value.strip().lower()
    if (
        not name
        or len(name) > MAX_NAME
        or not name.isascii()
        or not name.isidentifier()
    ):
        raise UsageError(tr("Enter the automation name from its Skrix declaration."))
    return name


async def _guild(interaction: rcrd.Interaction) -> int:
    guild_id = interaction.guild_id
    member = interaction.member
    if guild_id is None or member is None:
        raise UsageError(tr("Automation management is available in servers."))
    permissions = member.permissions
    if permissions is None:
        permissions = await member.fetch_permissions()
    if not permissions & (_MANAGE_GUILD | rcrd.Permissions.ADMINISTRATOR):
        raise UsageError(tr("You need the Manage Server permission."))
    if not Database.is_initialized():
        raise UsageError(tr("The database is unavailable."))
    return guild_id


async def _source(file: rcrd.Attachment) -> str:
    if file.size > MAX_SOURCE_BYTES:
        raise UsageError(
            tr("Upload a UTF-8 Skrix file up to {n} bytes.", n=MAX_SOURCE_BYTES)
        )
    try:
        return (await file.read()).decode("utf-8-sig")
    except UnicodeError as error:
        raise UsageError(tr("The script must use UTF-8 encoding.")) from error
    except rcrd.HTTPException as error:
        raise UsageError(
            tr("Discord could not download the script. Upload it again.")
        ) from error


class AutomationBundle(
    PikiBundle,
    name="Advanced Automations",
    default_member_permissions=_MANAGE_GUILD,
    contexts=[rcrd.InteractionContextType.GUILD],
):
    """Manage server-specific Skrix triggers."""

    automation = PikiGroup("automation", "Manage automations for this server.")

    def __init__(self, automations: Automations) -> None:
        self.automations = automations

    @property
    def _events(self) -> dict[str, AutomationEvent]:
        return self.automations.bot.automations.events

    @rcrd.error_handler
    async def handle_automation_error(
        self, interaction: rcrd.Interaction, error: Exception
    ) -> None:
        if isinstance(error, (UsageError, SkrixError, store.AutomationError)):
            await interaction.respond(
                explain_error(error)[:2000],
                ephemeral=True,
                allowed_mentions=_NO_MENTIONS,
            )
            return
        raise error

    @automation.command("list")
    async def list_automations(self, interaction: rcrd.Interaction) -> None:
        """List the server's automation rules."""
        guild_id = await _guild(interaction)
        rows = await store.list_rules(guild_id)
        lines = [
            f"`{row.name}` · {tr('enabled') if row.enabled else tr('disabled')}"
            for row in rows
        ]
        lines = lines or [tr("No automations saved.")]
        if system := self.automations.system:
            disabled = await store.disabled_system(guild_id)
            lines.append(
                "\n" + tr("**From modules and plugins** (managed in the dashboard)")
            )
            for automation, rule in system:
                off = (automation.extension, rule.name) in disabled
                lines.append(
                    f"`{rule.name}` · {self.automations.title(automation)} · "
                    f"{tr('disabled') if off else tr('enabled')}"
                )
        await interaction.respond(
            "\n".join(lines)[:2000], ephemeral=True, allowed_mentions=_NO_MENTIONS
        )

    @automation.command()
    async def install(
        self, interaction: rcrd.Interaction, script: rcrd.Attachment
    ) -> None:
        """Validate and save a Skrix file. Enable new or edited scripts separately.

        Parameters
        ----------
        script:
            The Skrix file to save, in UTF-8
        """
        guild_id = await _guild(interaction)
        await interaction.defer(ephemeral=True)
        try:
            source = await _source(script)
            rule = compile_rule(source, events=self._events)
            await store.save_rule(guild_id, rule.name, source)
        except (UsageError, SkrixError, store.AutomationError) as error:
            content = str(error)[:2000]
        else:
            self.automations.invalidate(guild_id)
            content = tr(
                "Saved `{name}`. Check its status with `/automation list`.",
                name=rule.name,
            )
        await interaction.edit_original_response(
            content=content, allowed_mentions=_NO_MENTIONS
        )

    @automation.command()
    async def validate(
        self, interaction: rcrd.Interaction, script: rcrd.Attachment
    ) -> None:
        """Check a Skrix file without saving or executing it.

        Parameters
        ----------
        script:
            The Skrix file to check, in UTF-8
        """
        await _guild(interaction)
        await interaction.defer(ephemeral=True)
        try:
            rule = compile_rule(await _source(script), events=self._events)
        except (UsageError, SkrixError) as error:
            content = str(error)[:2000]
        else:
            # The names of the events are part of Skrix, so they are not translated.
            events = ", ".join(f"`{event}`" for event in sorted(rule.handlers))
            content = tr(
                "`{name}` is valid for {events}.", name=rule.name, events=events
            )
        await interaction.edit_original_response(
            content=content, allowed_mentions=_NO_MENTIONS
        )

    @automation.command()
    async def preview(
        self, interaction: rcrd.Interaction, name: str, event: str
    ) -> None:
        """Preview a saved rule with sample data, without sending messages.

        Parameters
        ----------
        name:
            The name of the saved automation
        event:
            The event to simulate, such as message create or member join
        """
        guild_id = await _guild(interaction)
        row = await store.get_rule(guild_id, _name(name))
        kind = " ".join(event.lower().replace("_", " ").split())
        custom = self._events.get(kind)
        if custom is None and kind not in Event:
            raise UsageError(
                tr(
                    "Use one of: {events}.",
                    events=", ".join(f"`{item}`" for item in (*Event, *self._events)),
                )
            )
        sample: dict[str, dict[str, Any]] = {}
        for path, variable in custom.variables.items() if custom is not None else ():
            group, _, item = path.partition("::")
            sample.setdefault(group, {})[item] = variable.example
        has_message = kind in {Event.MESSAGE_CREATE, Event.MESSAGE_UPDATE}
        channel_id = interaction.channel_id
        plan = run_rule(
            compile_rule(row.source, events=self._events),
            kind,
            {
                "event": {"name": kind},
                "guild": {"id": guild_id},
                "channel": {"id": channel_id} if has_message else None,
                "message": {"id": 1, "content": "hello", "channel_id": channel_id}
                if has_message
                else None,
                "member": {
                    "id": 2,
                    "name": "sample_member",
                    "display_name": "Sample Member",
                }
                if custom is None or custom.member
                else None,
                **sample,
            },
        )
        if not plan:
            await interaction.respond(
                tr("The sample event produced no messages."), ephemeral=True
            )
            return
        output = "\n\n".join(
            tr(
                "Channel {channel}",
                channel=send.destination(channel_id if has_message else None),
            )
            + f"\n{send.text}"
            for send in plan
        )
        await interaction.respond(
            tr("Preview with sample data."),
            files=[rcrd.File(output.encode(), "preview.txt")],
            ephemeral=True,
        )

    @automation.command()
    async def download(self, interaction: rcrd.Interaction, name: str) -> None:
        """Download a saved Skrix file.

        Parameters
        ----------
        name:
            The name of the saved automation
        """
        row = await store.get_rule(await _guild(interaction), _name(name))
        await interaction.respond(
            files=[rcrd.File(row.source.encode(), f"{row.name}.skrix")], ephemeral=True
        )

    @automation.command()
    async def enable(
        self, interaction: rcrd.Interaction, name: str, enabled: bool = True
    ) -> None:
        """Enable a script, or disable it with enabled set to false.

        Parameters
        ----------
        name:
            The name of the saved automation
        enabled:
            True to enable it, which is the default, or False to disable it
        """
        guild_id = await _guild(interaction)
        name = _name(name)
        await store.set_enabled(guild_id, name, enabled)
        self.automations.invalidate(guild_id)
        await interaction.respond(
            tr("`{name}` is now enabled.", name=name)
            if enabled
            else tr("`{name}` is now disabled.", name=name),
            ephemeral=True,
        )

    @automation.command()
    async def delete(self, interaction: rcrd.Interaction, name: str) -> None:
        """Delete a saved automation from the server.

        Parameters
        ----------
        name:
            The name of the saved automation
        """
        guild_id = await _guild(interaction)
        name = _name(name)
        await store.delete_rule(guild_id, name)
        self.automations.invalidate(guild_id)
        await interaction.respond(tr("Deleted `{name}`.", name=name), ephemeral=True)

    @automation.command()
    async def ignore(
        self, interaction: rcrd.Interaction, channel: rcrd.Channel, ignored: bool = True
    ) -> None:
        """Exclude a channel from automation triggers and deliveries.

        Parameters
        ----------
        channel:
            The channel to exclude
        ignored:
            True to ignore it, which is the default, or False to include it again
        """
        guild_id = await _guild(interaction)
        if channel.guild_id != guild_id:
            raise UsageError(tr("Select a channel in this server."))
        await store.set_ignored(guild_id, channel.id, ignored)
        self.automations.invalidate(guild_id)
        await interaction.respond(
            tr("{channel} is now ignored.", channel=f"<#{channel.id}>")
            if ignored
            else tr("{channel} is now included.", channel=f"<#{channel.id}>"),
            ephemeral=True,
            allowed_mentions=_NO_MENTIONS,
        )

    @rcrd.listen("READY")
    async def on_ready(self, _: rcrd.Ready) -> None:
        self.automations.publish()

    # The automations of other modules work even if this one is off, so the runtime checks it.

    @rcrd.listen("MESSAGE_CREATE")
    @ignores_switch
    async def on_message_create(self, message: rcrd.Message) -> None:
        await self._message(Event.MESSAGE_CREATE, message)

    @rcrd.listen("MESSAGE_UPDATE")
    @ignores_switch
    async def on_message_update(self, message: rcrd.Message) -> None:
        await self._message(Event.MESSAGE_UPDATE, message)

    async def _message(self, kind: Event, message: rcrd.Message) -> None:
        author = message.author
        if (
            message.guild_id is None
            or author is None
            or author.bot
            or message.webhook_id is not None
        ):
            return
        content = message.content
        await self.automations.dispatch(
            kind,
            message.guild_id,
            {
                "message": {
                    "id": message.id,
                    "content": content,
                    "channel_id": message.channel_id,
                },
                "member": _user(author, message.member),
            },
            source=message,
        )

    @rcrd.listen("GUILD_MEMBER_ADD")
    @ignores_switch
    async def on_member_join(self, member: rcrd.Member) -> None:
        if (
            member.guild_id is not None
            and member.user is not None
            and not member.user.bot
        ):
            await self.automations.dispatch(
                Event.MEMBER_JOIN,
                member.guild_id,
                {"member": _user(member.user, member), "message": None},
            )

    @rcrd.listen("GUILD_MEMBER_REMOVE")
    @ignores_switch
    async def on_member_leave(self, event: rcrd.GuildUser) -> None:
        if not event.user.bot:
            await self.automations.dispatch(
                Event.MEMBER_LEAVE,
                event.guild_id,
                {"member": _user(event.user), "message": None},
            )


def _user(user: rcrd.User, member: rcrd.Member | None = None) -> dict[str, str | int]:
    return {
        "id": user.id,
        "name": user.username,
        "display_name": member.display_name
        if member is not None
        else user.display_name,
    }

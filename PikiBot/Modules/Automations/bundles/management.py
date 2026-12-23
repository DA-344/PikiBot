"""Management commands and event listeners for Advanced Automations."""

from __future__ import annotations

import rcrd
from rcrd.commands import UsageError

from PikiBot.API import Database, PikiBundle, PikiGroup

from ..core import store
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
        raise UsageError("Enter the automation name from its Skrix declaration.")
    return name


async def _guild(interaction: rcrd.Interaction) -> int:
    guild_id = interaction.guild_id
    member = interaction.member
    if guild_id is None or member is None:
        raise UsageError("Automation management is available in servers.")
    permissions = member.permissions
    if permissions is None:
        permissions = await member.fetch_permissions()
    if not permissions & (_MANAGE_GUILD | rcrd.Permissions.ADMINISTRATOR):
        raise UsageError("You need the Manage Server permission.")
    if not Database.is_initialized():
        raise UsageError("The database is unavailable.")
    return guild_id


async def _source(file: rcrd.Attachment) -> str:
    if file.size > MAX_SOURCE_BYTES:
        raise UsageError(f"Upload a UTF-8 Skrix file up to {MAX_SOURCE_BYTES} bytes.")
    try:
        return (await file.read()).decode("utf-8-sig")
    except UnicodeError as error:
        raise UsageError("The script must use UTF-8 encoding.") from error
    except rcrd.HTTPException as error:
        raise UsageError(
            "Discord could not download the script. Upload it again."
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

    @rcrd.error_handler
    async def handle_automation_error(
        self, interaction: rcrd.Interaction, error: Exception
    ) -> None:
        if isinstance(error, (UsageError, SkrixError, store.AutomationError)):
            await interaction.respond(
                str(error)[:2000], ephemeral=True, allowed_mentions=_NO_MENTIONS
            )
            return
        raise error

    @automation.command("list")
    async def list_automations(self, interaction: rcrd.Interaction) -> None:
        """List the server's automation rules."""
        rows = await store.list_rules(await _guild(interaction))
        lines = [
            f"`{row.name}` · {'enabled' if row.enabled else 'disabled'}" for row in rows
        ]
        await interaction.respond(
            "\n".join(lines) or "No automations saved.", ephemeral=True
        )

    @automation.command()
    async def install(
        self, interaction: rcrd.Interaction, script: rcrd.Attachment
    ) -> None:
        """Validate and save a Skrix file. Enable new or edited scripts separately."""
        guild_id = await _guild(interaction)
        await interaction.defer(ephemeral=True)
        try:
            source = await _source(script)
            rule = compile_rule(source)
            await store.save_rule(guild_id, rule.name, source)
        except (UsageError, SkrixError, store.AutomationError) as error:
            content = str(error)[:2000]
        else:
            self.automations.invalidate(guild_id)
            content = f"Saved `{rule.name}`. Check its status with `/automation list`."
        await interaction.edit_original_response(
            content=content, allowed_mentions=_NO_MENTIONS
        )

    @automation.command()
    async def validate(
        self, interaction: rcrd.Interaction, script: rcrd.Attachment
    ) -> None:
        """Check a Skrix file without saving or executing it."""
        await _guild(interaction)
        await interaction.defer(ephemeral=True)
        try:
            rule = compile_rule(await _source(script))
        except (UsageError, SkrixError) as error:
            content = str(error)[:2000]
        else:
            events = ", ".join(sorted(rule.handlers))
            content = f"`{rule.name}` is valid for {events}."
        await interaction.edit_original_response(
            content=content, allowed_mentions=_NO_MENTIONS
        )

    @automation.command()
    async def preview(
        self, interaction: rcrd.Interaction, name: str, event: str
    ) -> None:
        """Preview a saved rule with sample data, without sending messages."""
        guild_id = await _guild(interaction)
        row = await store.get_rule(guild_id, _name(name))
        try:
            kind = Event(event.strip().lower().replace("_", " "))
        except ValueError as error:
            raise UsageError(f"Use one of: {', '.join(Event)}.") from error
        has_message = kind in {Event.MESSAGE_CREATE, Event.MESSAGE_UPDATE}
        channel_id = interaction.channel_id
        plan = run_rule(
            compile_rule(row.source),
            kind,
            {
                "event": {"name": kind.value},
                "guild": {"id": guild_id},
                "channel": {"id": channel_id} if has_message else None,
                "message": {"id": 1, "content": "hello", "channel_id": channel_id}
                if has_message
                else None,
                "member": {
                    "id": 2,
                    "name": "sample_member",
                    "display_name": "Sample Member",
                },
            },
        )
        if not plan:
            await interaction.respond(
                "The sample event produced no messages.", ephemeral=True
            )
            return
        output = "\n\n".join(
            f"Channel {send.destination(channel_id if has_message else None)}\n{send.text}"
            for send in plan
        )
        await interaction.respond(
            "Preview with sample data.",
            files=[rcrd.File(output.encode(), "preview.txt")],
            ephemeral=True,
        )

    @automation.command()
    async def download(self, interaction: rcrd.Interaction, name: str) -> None:
        """Download a saved Skrix file."""
        row = await store.get_rule(await _guild(interaction), _name(name))
        await interaction.respond(
            files=[rcrd.File(row.source.encode(), f"{row.name}.skrix")], ephemeral=True
        )

    @automation.command()
    async def enable(
        self, interaction: rcrd.Interaction, name: str, enabled: bool = True
    ) -> None:
        """Enable a script, or disable it with enabled set to false."""
        guild_id = await _guild(interaction)
        name = _name(name)
        await store.set_enabled(guild_id, name, enabled)
        self.automations.invalidate(guild_id)
        await interaction.respond(
            f"`{name}` is now {'enabled' if enabled else 'disabled'}.", ephemeral=True
        )

    @automation.command()
    async def delete(self, interaction: rcrd.Interaction, name: str) -> None:
        """Delete a saved automation from the server."""
        guild_id = await _guild(interaction)
        name = _name(name)
        await store.delete_rule(guild_id, name)
        self.automations.invalidate(guild_id)
        await interaction.respond(f"Deleted `{name}`.", ephemeral=True)

    @automation.command()
    async def ignore(
        self, interaction: rcrd.Interaction, channel: rcrd.Channel, ignored: bool = True
    ) -> None:
        """Exclude a channel from automation triggers and deliveries."""
        guild_id = await _guild(interaction)
        if channel.guild_id != guild_id:
            raise UsageError("Select a channel in this server.")
        await store.set_ignored(guild_id, channel.id, ignored)
        self.automations.invalidate(guild_id)
        status = "ignored" if ignored else "included"
        await interaction.respond(
            f"<#{channel.id}> is now {status}.",
            ephemeral=True,
            allowed_mentions=_NO_MENTIONS,
        )

    @rcrd.listen("MESSAGE_CREATE")
    async def on_message_create(self, message: rcrd.Message) -> None:
        await self._message(Event.MESSAGE_CREATE, message)

    @rcrd.listen("MESSAGE_UPDATE")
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

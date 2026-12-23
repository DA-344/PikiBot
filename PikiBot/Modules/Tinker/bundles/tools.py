"""
PikiBot Noncommercial License 1.1.0

(c) Copyright 2026-present, DA-344
"""

from __future__ import annotations

import ast
import asyncio
import difflib
import dis
import functools
import inspect
import io
import statistics
import time
from collections.abc import Awaitable, Callable
from pathlib import Path
from typing import TYPE_CHECKING, Any, Concatenate
from urllib.parse import urlencode, urlsplit
from urllib.request import Request, urlopen

import rcrd
from rcrd import commands
from sqlalchemy.exc import NoSuchTableError

from PikiBot.API import Context, Database, PikiBundle, group

from ..core import extensions
from ..core.actions import run_python, run_sql, schema, shell
from ..core.console import (
    COMPONENTS_V2,
    GRAY,
    GREEN,
    NO_PINGS,
    RED,
    Console,
    button,
    card,
    send,
)
from ..core.invoke import RawCommand, copy_message, invoke, invoke_checked
from ..core.permissions import trace_permissions
from ..core.repl import format_error
from ..core.shell import pip_command
from ..core.text import clean_code, paginate, table
from .panel import extension_page, form, render

if TYPE_CHECKING:
    from ..core.console import Tinker

__all__ = ("TinkerBundle",)

MAX_FILE = 8 * 1024 * 1024
LANGUAGES = {
    ".cfg": "ini",
    ".md": "md",
    ".toml": "toml",
    ".yaml": "yaml",
    ".yml": "yaml",
}


class NotOwner(commands.CheckFailed):
    """Someone who does not own the bot used a command."""


def guarded[**P](
    func: Callable[Concatenate[TinkerBundle, rcrd.Interaction, P], Awaitable[None]],
) -> Callable[Concatenate[TinkerBundle, rcrd.Interaction, P], Awaitable[None]]:
    """Only let owners use a button or a form, and show its errors.

    The checks and the error handler of a bundle only apply to commands, so every listener needs
    this.
    """

    @functools.wraps(func)
    async def wrapper(
        self: TinkerBundle,
        interaction: rcrd.Interaction,
        /,
        *args: P.args,
        **kwargs: P.kwargs,
    ) -> None:
        if not await self.allowed(interaction):
            return
        try:
            self.check_unlocked(interaction)
            await func(self, interaction, *args, **kwargs)
        except Exception as error:
            await self.on_listener_error(interaction, error)

    return wrapper


class TinkerBundle(PikiBundle, name="Tinker"):
    """Tools for the owners of the bot."""

    def __init__(self, tinker: Tinker) -> None:
        self.tinker = tinker
        self.bot = tinker.bot

    # Access and errors

    @rcrd.check
    async def owners_only(self, ctx: Context) -> bool:
        if not await self.bot.is_owner(ctx.author):
            raise NotOwner("Only the owners of the bot can use this.")
        return True

    async def allowed(self, interaction: rcrd.Interaction) -> bool:
        """Whether an owner used a button or a form. Others are told that they cannot."""
        author = interaction.author
        if author is not None and await self.bot.is_owner(author):
            return True
        await interaction.respond(
            "Only the owners of the bot can use this.", ephemeral=True
        )
        return False

    def check_unlocked(self, interaction: rcrd.Interaction) -> None:
        """Refuse the buttons of a panel that is waiting for an extension.

        They are disabled, but one can be used before Discord shows that.
        """
        change, message = self.tinker.change, interaction.message
        if change is not None and message is not None:
            if message.id == change.message_id:
                raise commands.UsageError(str(change))

    @rcrd.error_handler
    async def on_command_error(self, ctx: Context, error: Exception) -> None:
        if isinstance(error, NotOwner):
            return
        await self.show_error(ctx, error)

    async def show_error(self, ctx: Context, error: Exception) -> None:
        if isinstance(error, commands.UsageError):
            await send(ctx, card("❌ That did not work", str(error), color=RED))
            return
        await self.tinker.show(
            ctx,
            f"❌ {type(error).__name__}",
            format_error(error),
            # The end of a traceback is the part that says what happened.
            page=1_000_000,
            language="py",
            color=RED,
        )

    async def on_listener_error(
        self, interaction: rcrd.Interaction, error: Exception
    ) -> None:
        if isinstance(error, commands.UsageError):
            result = card("❌ That did not work", str(error), color=RED)
        else:
            text = f"```py\n{self.error_text(error)}\n```"
            result = card(f"❌ {type(error).__name__}", text, color=RED)
        components = [result]
        try:
            await interaction.respond(
                components=components, flags=COMPONENTS_V2, ephemeral=True
            )
        except (rcrd.DiscordException, RuntimeError):
            # The interaction already has a response.
            await interaction.followup(
                components=components, flags=COMPONENTS_V2, ephemeral=True
            )

    def error_text(self, error: BaseException) -> str:
        """The end of a traceback, to show it in a card with something else."""
        return paginate(self.tinker.redact(format_error(error)))[-1]

    async def read_code(self, ctx: Context, text: str, kind: str) -> str | None:
        """Get the code of a command, from its text or from an attached file.

        If there is none, this responds with a button to write it in a form.
        """
        if text.strip():
            return clean_code(text)
        if ctx.message is not None and ctx.message.attachments:
            data = await ctx.message.attachments[0].read()
            return data.decode("utf-8-sig")
        await send(
            ctx,
            card(
                "✏️ There is no code",
                "Write it after the command, attach a file or use the form.",
            ),
            rcrd.ActionRow(
                [
                    button(
                        f"new:{kind}", "Open form", "✏️", style=rcrd.ButtonStyle.PRIMARY
                    )
                ]
            ),
        )
        return None

    # Panel

    @group("tinker", "Tools for the owners of the bot", aliases=["tk"], hidden=True)
    async def tinker_group(self, ctx: Context, *, command: str = "") -> None:
        """Open the panel."""
        if command:
            word = command.split()[0]
            names = [
                name
                for node in self.tinker_group.commands.values()
                for name in (node.name, *getattr(node, "aliases", ()))
            ]
            close = difflib.get_close_matches(word.casefold(), names, 1)
            hint = f" Did you mean `{close[0]}`?" if close else ""
            raise commands.UsageError(f"`{word[:50]}` is not a tool.{hint}")
        await send(ctx, *await render(self.tinker, "home"))

    @tinker_group.prefix_command("help", aliases=["commands"])
    async def show_help(self, ctx: Context) -> None:
        """List the tools."""
        lines: list[str] = []
        for node in self.tinker_group.commands.values():
            inner = getattr(node, "callback_command", None) or node
            usage = inner.usage.partition(" ")[2]
            lines.append(f"**{usage}** · {node.description}")
        await send(
            ctx,
            card("🔧 Tools", "\n".join(lines), footer="Use them after tinker or tk"),
        )

    # Python

    @tinker_group.prefix_command("py", aliases=["python", "eval"], cls=RawCommand)
    async def python(self, ctx: Context, *, code: str = "") -> None:
        """Run Python code."""
        if source := await self.read_code(ctx, code, "python"):
            await run_python(self.tinker, ctx, source)

    @tinker_group.prefix_command("inspect", aliases=["pyi"], cls=RawCommand)
    async def inspect_code(self, ctx: Context, *, code: str = "") -> None:
        """Run Python code and describe the objects it produces."""
        if source := await self.read_code(ctx, code, "python"):
            await run_python(self.tinker, ctx, source, inspect=True)

    @tinker_group.prefix_command("retain")
    async def retain(self, ctx: Context, keep: bool | None = None) -> None:
        """Choose whether Python variables are kept between runs."""
        repl = self.tinker.repl
        if keep is not None:
            repl.set_retain(keep)
        text = (
            "Variables are kept between runs."
            if repl.retain
            else "Every run starts without variables."
        )
        await send(
            ctx,
            card("🐍 Variables", text, footer="Change it with retain yes or retain no"),
        )

    @tinker_group.prefix_command("dis", cls=RawCommand)
    async def disassemble(self, ctx: Context, *, code: str = "") -> None:
        """Show the bytecode of Python code."""
        if source := await self.read_code(ctx, code, "python"):
            flags = ast.PyCF_ALLOW_TOP_LEVEL_AWAIT
            buffer = io.StringIO()
            dis.dis(compile(source, "<tinker dis>", "exec", flags, True), file=buffer)
            await self.tinker.show(ctx, "⚙️ Bytecode", buffer.getvalue())

    @tinker_group.prefix_command("ast", cls=RawCommand)
    async def syntax_tree(self, ctx: Context, *, code: str = "") -> None:
        """Show the syntax tree of Python code."""
        if source := await self.read_code(ctx, code, "python"):
            tree = ast.dump(ast.parse(source, "<tinker ast>"), indent=2)
            await self.tinker.show(ctx, "🌳 Syntax tree", tree, language="py")

    # Other languages

    @tinker_group.prefix_command("shell", aliases=["sh", "bash", "ps"], cls=RawCommand)
    async def shell_command(self, ctx: Context, *, command: str = "") -> None:
        """Run a command in the shell of the system."""
        if source := await self.read_code(ctx, command, "shell"):
            await shell(self.tinker, ctx, source)

    @tinker_group.prefix_command("git", cls=RawCommand)
    async def git(self, ctx: Context, *, arguments: str) -> None:
        """Run git."""
        await shell(self.tinker, ctx, f"git {clean_code(arguments)}", title="🌿 Git")

    @tinker_group.prefix_command("pip", cls=RawCommand)
    async def pip(self, ctx: Context, *, arguments: str) -> None:
        """Run pip in the environment of the bot."""
        command = pip_command(clean_code(arguments))
        await shell(self.tinker, ctx, command, title="📦 pip")

    @tinker_group.group("sql", "Run a query in the database of the bot")
    async def sql(self, ctx: Context, *, query: str = "") -> None:
        """Run a query in the database of the bot."""
        self.require_database()
        if source := await self.read_code(ctx, query, "sql"):
            await run_sql(self.tinker, ctx, source)

    @sql.prefix_command("schema", aliases=["tables"])
    async def sql_schema(self, ctx: Context, name: str | None = None) -> None:
        """List the tables, or the columns of one."""
        self.require_database()
        try:
            text = await schema(name)
        except NoSuchTableError:
            raise commands.UsageError(f"There is no table called `{name}`.") from None
        await self.tinker.show(ctx, f"🗃️ {name or 'Tables'}", text)

    @staticmethod
    def require_database() -> None:
        if not Database.is_initialized():
            raise commands.UsageError("The bot is not connected to a database.")

    # Files

    @tinker_group.prefix_command("cat", cls=RawCommand)
    async def cat(self, ctx: Context, *, path: str) -> None:
        """Read a file or list a folder. Add #L10-20 to only read some lines."""
        name, _, span = path.strip("`").partition("#L")
        file = Path(name).expanduser()
        if file.is_dir():
            entries = sorted(
                file.iterdir(), key=lambda e: (e.is_file(), e.name.lower())
            )
            names = [
                f"{entry.name}{'/' if entry.is_dir() else ''}" for entry in entries
            ]
            await self.tinker.show(ctx, f"📁 {name}", "\n".join(names))
            return
        if not file.is_file():
            raise commands.UsageError(f"`{name}` does not exist.")
        if (size := file.stat().st_size) > MAX_FILE:
            raise commands.UsageError(f"`{name}` is too large ({size:,} bytes).")
        try:
            text = await asyncio.to_thread(file.read_text, "utf-8")
        except UnicodeDecodeError:
            raise commands.UsageError(f"`{name}` is not a text file.") from None
        if span:
            first, _, last = span.partition("-")
            try:
                start, end = int(first), int(last.lstrip("L") or first)
            except ValueError:
                raise commands.UsageError(
                    "Use lines such as `#L10` or `#L10-20`."
                ) from None
            text = "\n".join(text.split("\n")[max(start, 1) - 1 : end])
        await self.tinker.show(
            ctx,
            f"📄 {file.name}{f' · lines {span}' if span else ''}",
            text,
            language=LANGUAGES.get(file.suffix, file.suffix[1:]),
            filename=file.name,
        )

    @tinker_group.prefix_command("curl", aliases=["fetch"], cls=RawCommand)
    async def curl(self, ctx: Context, *, url: str) -> None:
        """Download a text from the internet."""
        url = url.strip("<>")
        # urlopen also supports other schemes, such as file.
        if urlsplit(url).scheme not in ("http", "https"):
            raise commands.UsageError("The URL has to start with `https://`.")

        def download() -> tuple[bytes, int, str]:
            request = Request(url, headers={"User-Agent": "Mozilla/5.0"})
            with urlopen(request, timeout=20) as response:
                kind = response.headers.get_content_type()
                return response.read(MAX_FILE), response.status, kind

        async with Console(self.tinker, ctx, "🌐 Download", url) as console:
            data, status, kind = await asyncio.to_thread(download)
            console.write(data.decode("utf-8", "replace"))
            console.language = kind.rpartition("/")[2] if kind != "text/plain" else ""
            console.status = f"✅ {status} · {kind} · {len(data):,} bytes"

    # Commands

    def used_message(self, ctx: Context) -> rcrd.Message:
        assert ctx.message is not None
        return ctx.message

    async def as_user(self, message: rcrd.Message, user: rcrd.User) -> rcrd.Message:
        """Copy a message as if someone else had sent it."""
        changes: dict[str, Any] = {"member": None}
        if message.guild_id is not None:
            try:
                member = await self.bot.http.fetch_member(message.guild_id, user.id)
            except rcrd.HTTPException as error:
                if error.status != 404:
                    raise
            else:
                changes["member"] = member.to_dict()
        data = user.to_dict()
        changes["author"] = data.get("user") or data
        return copy_message(message, self.bot, **changes)

    @tinker_group.prefix_command("as", aliases=["su"], cls=RawCommand)
    async def as_command(self, ctx: Context, user: rcrd.User, *, command: str) -> None:
        """Use a command as another user."""
        message = await self.as_user(self.used_message(ctx), user)
        await invoke(self.bot, message, command)

    @tinker_group.prefix_command("in", cls=RawCommand)
    async def in_channel(
        self, ctx: Context, channel: rcrd.TextChannel, *, command: str
    ) -> None:
        """Use a command in another channel."""
        # Replies need a message of the same channel.
        notice = await channel.send(
            f"-# {ctx.author.mention} used a command here.", allowed_mentions=NO_PINGS
        )
        message = copy_message(
            self.used_message(ctx),
            self.bot,
            id=notice.id,
            channel_id=channel.id,
        )
        await invoke(self.bot, message, command)

    @tinker_group.prefix_command("force", aliases=["sudo"], cls=RawCommand)
    async def force(self, ctx: Context, *, command: str) -> None:
        """Use a command without its checks."""
        await invoke(self.bot, self.used_message(ctx), command, raw=True)

    @tinker_group.prefix_command("debug", aliases=["dbg"], cls=RawCommand)
    async def debug(self, ctx: Context, *, command: str) -> None:
        """Use a command, measure its time and show its errors."""
        async with Console(self.tinker, ctx, "🐞 Debug", command) as console:
            used = await invoke_checked(self.bot, self.used_message(ctx), command)
            console.line(f"{used.command.qualified_name} did not raise any errors.")
            for name, value in used.arguments.items():
                console.line(f"{name} = {value!r}")

    @tinker_group.prefix_command("repeat", cls=RawCommand)
    async def repeat(self, ctx: Context, times: int, *, command: str) -> None:
        """Use a command several times.

        Every use comes from the same message, so commands that ignore repeated messages, such as
        payments, only work once.
        """
        async with Console(self.tinker, ctx, "🔁 Repeat", command) as console:
            for index in range(times):
                await invoke(self.bot, self.used_message(ctx), command)
                console.line(f"{index + 1} of {times}")

    @tinker_group.prefix_command("source", aliases=["src"])
    async def source(self, ctx: Context, *, command: str) -> None:
        """Show the code of a command."""
        node, rest, _ = self.bot.commands._search_text(command, ctx.guild_id)
        if node is None or rest.strip():
            raise commands.UsageError(f"There is no command called `{command}`.")
        function = inspect.unwrap(getattr(node.callback, "__func__", node.callback))
        lines, start = inspect.getsourcelines(function)
        file = Path(inspect.getfile(function))
        await self.tinker.show(
            ctx,
            f"📜 {node.qualified_name}",
            inspect.cleandoc("\n" + "".join(lines)),
            language="py",
            status=f"{file.name}, line {start}",
            filename=file.name,
        )

    # Running

    @tinker_group.prefix_command("jobs", aliases=["tasks"])
    async def jobs(self, ctx: Context) -> None:
        """List what is running, with buttons to stop it."""
        await send(ctx, *await render(self.tinker, "jobs"))

    @tinker_group.prefix_command("stop", aliases=["cancel"])
    async def stop(self, ctx: Context, number: int | None = None) -> None:
        """Stop something that is running, or everything if no number is given."""
        jobs = self.tinker.jobs
        chosen = (
            list(jobs.values())
            if number is None
            else [jobs[number]]
            if number in jobs
            else []
        )
        if not chosen:
            raise commands.UsageError("There is nothing to stop.")
        for job in chosen:
            job.stop()
        await send(
            ctx,
            card(
                "⏹️ Stopped",
                "\n".join(f"**{j.id}** · {j.title}" for j in chosen),
                color=GRAY,
            ),
        )

    # Management

    def find_extension(self, name: str) -> extensions.Found:
        if (item := extensions.find(self.bot, name)) is None:
            raise commands.UsageError(f"There is no extension called `{name}`.")
        return item

    async def change_extension(self, action: str, item: extensions.Found) -> str:
        """Load, reload or unload an extension, and describe the result."""
        try:
            if action == "unload":
                if item.name == "Tinker":
                    return "❌ Tinker cannot unload itself, but it can be reloaded."
                await self.bot.unload_extension(item.name)
            elif item.loaded:
                await self.bot.reload_extension(item.name, force_dependency_check=True)
            else:
                await self.bot.load_extension(item.path)
        except Exception as error:
            # The first exceptions only say that the extension could not be loaded.
            cause: BaseException = error
            while cause.__cause__ is not None:
                cause = cause.__cause__
            text = self.error_text(cause)
            return f"❌ **{item.name}** could not be loaded.\n```py\n{text}\n```"
        return f"✅ **{item.name}** was {action}ed."

    async def change_extensions(self, ctx: Context, action: str, names: str) -> None:
        if names.casefold() == "all" and action == "reload":
            items = [item for item in extensions.discover(self.bot) if item.loaded]
        else:
            items = [self.find_extension(name) for name in names.split()]
        # This extension goes last, because the bundle that is running is replaced.
        items.sort(key=lambda item: item.name == "Tinker")
        results: list[str] = []
        for item in items:
            with self.tinker.changing(item, action):
                results.append(await self.change_extension(action, item))
        failed = any(result.startswith("❌") for result in results)
        await send(
            ctx,
            card(
                "🧩 Extensions",
                "\n".join(results),
                color=RED if failed else GREEN,
                footer="Use sync if slash commands changed",
            ),
        )

    @tinker_group.prefix_command("extensions", aliases=["ext"])
    async def show_extensions(self, ctx: Context) -> None:
        """List the extensions, with buttons to manage them."""
        await send(ctx, *await render(self.tinker, "extensions"))

    @tinker_group.prefix_command("load")
    async def load(self, ctx: Context, *, names: str) -> None:
        """Load extensions."""
        await self.change_extensions(ctx, "load", names)

    @tinker_group.prefix_command("reload", aliases=["rl"])
    async def reload(self, ctx: Context, *, names: str = "Tinker") -> None:
        """Reload extensions with their current files. Use all for every loaded one."""
        await self.change_extensions(ctx, "reload", names)

    @tinker_group.prefix_command("unload")
    async def unload(self, ctx: Context, *, names: str) -> None:
        """Unload extensions."""
        await self.change_extensions(ctx, "unload", names)

    async def sync_text(self, targets: list[int | None]) -> tuple[str, bool]:
        lines: list[str] = []
        failed = False
        for target in targets:
            place = "All servers" if target is None else f"Server {target}"
            try:
                synced = await self.bot.sync_commands(guild=target)
            except rcrd.HTTPException as error:
                failed = True
                lines.append(f"❌ **{place}** · {error}"[:1500])
            else:
                lines.append(f"✅ **{place}** · {len(synced)} commands")
        return "\n".join(lines), failed

    @tinker_group.prefix_command("sync")
    async def sync(self, ctx: Context, *, targets: str = "") -> None:
        """Register the slash commands. Use here or server IDs to only change those servers."""
        chosen: list[int | None] = []
        for word in targets.split():
            if word == "here" and ctx.guild_id is not None:
                chosen.append(ctx.guild_id)
            elif word.isdecimal():
                chosen.append(int(word))
            else:
                raise commands.UsageError("Use `here` or the IDs of servers.")
        text, failed = await self.sync_text(chosen or [None])
        await send(ctx, card("🔄 Sync", text, color=RED if failed else GREEN))

    async def ping_card(self, ctx: Context) -> None:
        async with Console(self.tinker, ctx, "📶 Ping") as console:
            times: list[float] = []
            for _ in range(5):
                start = time.perf_counter()
                await self.bot.http.fetch_me()
                times.append((time.perf_counter() - start) * 1000)
            console.line(
                f"Discord   {statistics.mean(times):7.1f} ms"
                f"  (± {statistics.stdev(times):.1f} in {len(times)} requests)"
            )
            if Database.is_initialized():
                start = time.perf_counter()
                async with Database.acquire() as session:
                    await (await session.connection()).exec_driver_sql("SELECT 1")
                elapsed = (time.perf_counter() - start) * 1000
                console.line(f"Database  {elapsed:7.1f} ms")

    @tinker_group.prefix_command("ping", aliases=["rtt"])
    async def ping(self, ctx: Context) -> None:
        """Measure how long Discord and the database take to answer."""
        await self.ping_card(ctx)

    @tinker_group.prefix_command("invite")
    async def invite(self, ctx: Context, *, permissions: str = "") -> None:
        """Get the link to add the bot, with permissions such as send_messages."""
        value = 0
        for name in permissions.split():
            try:
                value |= rcrd.Permissions[name.upper()]
            except KeyError:
                raise commands.UsageError(f"`{name}` is not a permission.") from None
        user = self.bot.user or await self.bot.http.fetch_me()
        query = urlencode(
            {
                "client_id": user.id,
                "scope": "bot applications.commands",
                "permissions": int(value),
            }
        )
        link = rcrd.Button(
            style=rcrd.ButtonStyle.LINK,
            label="Add to a server",
            url=f"https://discord.com/oauth2/authorize?{query}",
        )
        text = permissions.upper().replace(" ", ", ") or "No permissions"
        await send(ctx, card("🔗 Invite", text), rcrd.ActionRow([link]))

    @tinker_group.prefix_command("perms", aliases=["permtrace"])
    async def permissions(
        self,
        ctx: Context,
        member: rcrd.Member | None = None,
        channel: rcrd.GuildChannel | None = None,
    ) -> None:
        """Show the permissions of a member in a channel, and where they come from."""
        if ctx.guild_id is None or ctx.channel_id is None:
            raise commands.UsageError("This only works in a server.")
        http = self.bot.http
        guild = await ctx.get_guild() or await http.fetch_guild(ctx.guild_id)
        user_id = ctx.author.id if member is None else member.id
        target = await http.fetch_member(guild.id, user_id)
        place: Any = channel or await http.fetch_channel(ctx.channel_id)
        if isinstance(place, rcrd.Thread) and place.parent_id is not None:
            # Threads use the permissions of their channel.
            place = await http.fetch_channel(place.parent_id)
        result = trace_permissions(
            guild_id=guild.id,
            owner_id=guild.owner_id,
            member_id=user_id,
            member_roles=target.roles,
            roles={role.id: role for role in guild.roles},
            overwrites=place.permission_overwrites,
        )
        rows = [
            ("✔" if allowed else "✘", (permission.name or "").lower(), reason)
            for permission, (allowed, reason) in result.items()
        ]
        rows.sort(key=lambda row: (row[0] == "✘", row[1]))
        await self.tinker.show(
            ctx,
            f"🔐 {target.display_name} in #{place.name}",
            table(("", "Permission", "Because of"), rows),
            status=f"{sum(allowed for allowed, _ in result.values())} of {len(result)} allowed",
        )

    @tinker_group.prefix_command("shutdown", aliases=["logout"])
    async def shutdown(self, ctx: Context) -> None:
        """Turn off the bot."""
        await send(ctx, card("👋 Turning off", "The bot is disconnecting.", color=GRAY))
        # Closing the bot cancels the tasks of its commands, including this one.
        self._closing = asyncio.create_task(self.bot.close())

    # Buttons and forms

    @rcrd.component_listener("tinker:go:{page}")
    @guarded
    async def go(self, interaction: rcrd.Interaction, page: str) -> None:
        await interaction.update(
            components=await render(self.tinker, page), flags=COMPONENTS_V2
        )

    @rcrd.component_listener("tinker:choose")
    @guarded
    async def choose(self, interaction: rcrd.Interaction) -> None:
        await interaction.update(
            components=extension_page(self.tinker, interaction.values[0]),
            flags=COMPONENTS_V2,
        )

    @rcrd.component_listener("tinker:ext:{action}:{key}")
    @guarded
    async def on_extension(
        self, interaction: rcrd.Interaction, action: str, key: str
    ) -> None:
        item, message = self.find_extension(key), interaction.message
        with self.tinker.changing(item, action, message.id if message else None):
            # Nothing can be used until it ends, because the result replaces the page.
            await interaction.update(
                components=extension_page(self.tinker, key, locked=True),
                flags=COMPONENTS_V2,
            )
            notice = await self.change_extension(action, item)
        await interaction.edit_original_response(
            components=extension_page(self.tinker, key, notice), flags=COMPONENTS_V2
        )

    @rcrd.component_listener("tinker:new:{kind}")
    @guarded
    async def new(self, interaction: rcrd.Interaction, kind: str) -> None:
        title, fields = form(kind)
        await interaction.send_modal(f"tinker:run:{kind}", title, fields)

    @rcrd.modal_listener("tinker:run:{kind}")
    @guarded
    async def on_form(
        self, interaction: rcrd.Interaction, kind: str, code: str
    ) -> None:
        ctx = self.bot.get_context(interaction)
        run = {"python": run_python, "shell": shell, "sql": run_sql}[kind]
        await run(self.tinker, ctx, clean_code(code))

    @rcrd.component_listener("tinker:sync")
    @guarded
    async def on_sync(self, interaction: rcrd.Interaction) -> None:
        await interaction.defer(thinking=True)
        text, failed = await self.sync_text([None])
        await interaction.edit_original_response(
            components=[card("🔄 Sync", text, color=RED if failed else GREEN)],
            flags=COMPONENTS_V2,
        )

    @rcrd.component_listener("tinker:ping")
    @guarded
    async def on_ping(self, interaction: rcrd.Interaction) -> None:
        await self.ping_card(self.bot.get_context(interaction))

    @rcrd.component_listener("tinker:stop:{number}")
    @guarded
    async def on_stop(self, interaction: rcrd.Interaction, number: int) -> None:
        job = self.tinker.jobs.get(number)
        if job is None:
            await interaction.respond("That already ended.", ephemeral=True)
            return
        # The card of the job is updated when it ends.
        await interaction.respond(f"Stopping {job.title}.", ephemeral=True)
        job.stop()

    @rcrd.component_listener("tinker:page:{output}:{slot}:{page}")
    @guarded
    async def on_page(
        self, interaction: rcrd.Interaction, output: str, page: int
    ) -> None:
        if (found := self.tinker.outputs.get(output)) is None:
            await self.forgotten(interaction)
            return
        await interaction.update(
            components=found.render(page),
            flags=COMPONENTS_V2,
            allowed_mentions=NO_PINGS,
        )

    @rcrd.component_listener("tinker:file:{output}")
    @guarded
    async def on_file(self, interaction: rcrd.Interaction, output: str) -> None:
        if (found := self.tinker.outputs.get(output)) is None:
            await self.forgotten(interaction)
            return
        file = rcrd.File(found.text.encode(), found.filename)
        await interaction.respond(files=[file], ephemeral=True)

    @staticmethod
    async def forgotten(interaction: rcrd.Interaction) -> None:
        await interaction.respond(
            "The bot does not remember this output anymore. Run it again.",
            ephemeral=True,
        )

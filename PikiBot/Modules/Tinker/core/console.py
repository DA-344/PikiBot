"""
PikiBot Noncommercial License 1.1.0

(c) Copyright 2026-present, DA-344
"""

from __future__ import annotations

import asyncio
import itertools
import logging
import secrets
import time
from collections import OrderedDict
from collections.abc import Generator
from contextlib import contextmanager
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any, Self

import rcrd
from rcrd import commands

from PikiBot.API import Context, Database

from .extensions import Change, Found
from .repl import Repl, format_error
from .text import paginate

if TYPE_CHECKING:
    from types import TracebackType

    from PikiBot.API import Bot

__all__ = ("Console", "Job", "Output", "Tinker", "card", "send")

_log = logging.getLogger(__name__)

COMPONENTS_V2 = rcrd.MessageFlags.IS_COMPONENTS_V2
# Text displays notify the users they mention, unlike embeds.
NO_PINGS: dict[str, Any] = {"parse": []}

BLUE, GREEN, RED, GRAY = 0x4B8BBE, 0x3BA55D, 0xD83C3E, 0x747F8D
YELLOW = 0xF0B232
MAX_OUTPUTS = 50
MAX_CHARS = 1_000_000
FIRST_UPDATE, UPDATE_INTERVAL = 1.0, 2.0


def button(
    custom_id: str,
    label: str,
    emoji: str | None = None,
    *,
    style: rcrd.ButtonStyle = rcrd.ButtonStyle.SECONDARY,
    disabled: bool = False,
) -> rcrd.Button:
    return rcrd.Button(
        custom_id=f"tinker:{custom_id}",
        label=label,
        emoji=emoji,
        style=style,
        disabled=disabled,
    )


def card(
    title: str, *texts: str, color: int = BLUE, footer: str | None = None
) -> rcrd.Container:
    """Build a framed card. Every text is separated from the previous one with a line."""
    parts: list[Any] = [rcrd.TextDisplay(f"### {title}")]
    for text in texts:
        parts += [rcrd.Separator(), rcrd.TextDisplay(text[:3500])]
    if footer:
        parts.append(rcrd.TextDisplay(f"-# {footer}"))
    return rcrd.Container(parts, accent_color=color)


async def send(
    ctx: Context, *components: Any, ephemeral: bool = False
) -> rcrd.Message | None:
    """Respond with components that do not notify anyone."""
    return await ctx.respond(
        components=components,
        flags=COMPONENTS_V2,
        allowed_mentions=NO_PINGS,
        ephemeral=ephemeral,
    )


@dataclass(slots=True)
class Output:
    """A finished text that is shown in pages."""

    title: str
    text: str
    language: str = ""
    status: str = ""
    color: int = BLUE
    filename: str = "output.txt"
    id: str = field(default_factory=lambda: secrets.token_hex(6))
    pages: list[str] = field(init=False)

    def __post_init__(self) -> None:
        self.pages = paginate(self.text) if self.text.strip() else []

    def render(self, page: int = 0) -> list[Any]:
        """Build the card of a page, with buttons if there are more."""
        last = len(self.pages) - 1
        if last < 0:
            return [card(self.title, color=self.color, footer=self.status or "Empty")]
        page = min(max(page, 0), last)
        footer = [self.status] if self.status else []
        if last:
            footer.append(f"Page {page + 1} of {last + 1}")
        block = f"```{self.language}\n{self.pages[page]}\n```"
        result: list[Any] = [
            card(self.title, block, color=self.color, footer=" · ".join(footer))
        ]
        if last:
            row = [
                button(f"page:{self.id}:first:0", "First", "⏮️", disabled=page == 0),
                button(
                    f"page:{self.id}:back:{page - 1}",
                    "Previous",
                    "◀️",
                    disabled=page == 0,
                ),
                button(
                    f"page:{self.id}:next:{page + 1}",
                    "Next",
                    "▶️",
                    disabled=page == last,
                ),
                button(
                    f"page:{self.id}:last:{last}", "Last", "⏭️", disabled=page == last
                ),
                button(f"file:{self.id}", "Download", "📄"),
            ]
            result.append(rcrd.ActionRow(row))
        return result


@dataclass(eq=False, slots=True)
class Job:
    """Something that is running and can be stopped."""

    id: int
    title: str
    detail: str
    task: asyncio.Task[Any]
    started: float = field(default_factory=time.time)
    stopped: bool = False

    def stop(self) -> None:
        self.stopped = True
        self.task.cancel()


class Tinker:
    """The state shared by the commands and the panel."""

    def __init__(self, bot: Bot) -> None:
        self.bot = bot
        self.repl = Repl()
        self.started = int(time.time())
        self.jobs: dict[int, Job] = {}
        self.outputs: OrderedDict[str, Output] = OrderedDict()
        self.change: Change | None = None
        self._ids = itertools.count(1)

    @contextmanager
    def changing(
        self, item: Found, action: str, message_id: int | None = None
    ) -> Generator[None]:
        """Mark an extension as changing. Only one can change at a time.

        They share the imported modules and the tables of the database, and reloading this
        extension would forget the other changes.
        """
        if self.change is not None:
            raise commands.UsageError(str(self.change))
        if action == "unload":
            state = "Unloading"
        else:
            state = "Reloading" if item.loaded else "Loading"
        self.change = Change(item.key, item.name, state, message_id)
        try:
            yield
        finally:
            self.change = None

    def close(self) -> None:
        """Stop everything that is running, except the task that is unloading the extension."""
        for job in list(self.jobs.values()):
            if job.task is not asyncio.current_task():
                job.stop()

    def redact(self, text: str) -> str:
        """Hide the token of the bot and the password of the database."""
        engine = Database.__engine__
        password = None if engine is None else engine.url.password
        for secret in (self.bot._token, password):
            # Hiding a very short password would only make the text unreadable.
            if secret and len(secret) >= 6:
                text = text.replace(secret, "[hidden]")
        return text

    def remember(self, output: Output) -> Output:
        """Keep an output, so that its other pages can be shown."""
        output.text = self.redact(output.text)
        output.pages = paginate(output.text) if output.text.strip() else []
        if len(output.pages) > 1:
            self.outputs[output.id] = output
            while len(self.outputs) > MAX_OUTPUTS:
                self.outputs.popitem(last=False)
        return output

    async def show(
        self, ctx: Context, title: str, text: str, *, page: int = 0, **options: Any
    ) -> None:
        """Respond with a text that may need several pages."""
        await send(ctx, *self.remember(Output(title, text, **options)).render(page))

    def add_job(self, title: str, detail: str) -> Job:
        task = asyncio.current_task()
        assert task is not None
        job = Job(next(self._ids), title, self.redact(detail), task)
        self.jobs[job.id] = job
        return job


def _duration(seconds: float) -> str:
    if seconds < 1:
        return f"{seconds * 1000:.1f} ms"
    if seconds < 60:
        return f"{seconds:.2f} s"
    return f"{int(seconds // 60)} min {int(seconds % 60)} s"


class Console:
    """A card that shows the output of something while it runs.

    It is used as an asynchronous context manager. Quick runs only send the final card. Longer
    ones show the last page with a button to stop them, and become the final card when they end.
    Exceptions are shown instead of raised.
    """

    def __init__(
        self,
        tinker: Tinker,
        ctx: Context,
        title: str,
        detail: str = "",
        *,
        language: str = "",
        filename: str = "output.txt",
    ) -> None:
        self.tinker = tinker
        self.ctx = ctx
        self.title = title
        self.detail = detail
        self.language = language
        self.filename = filename
        self.status: str | None = None
        self.failed = False
        self._chunks: list[str] = []
        self._size = 0
        self._cut = False
        self._message: rcrd.Message | None = None
        self._done = asyncio.Event()

    @property
    def text(self) -> str:
        """Everything that was written, or the end of it if it was too long."""
        return ("[…]\n" if self._cut else "") + "".join(self._chunks)

    def write(self, text: str) -> int:
        """Add text to the output. This makes the console usable as the file of ``print``."""
        self._chunks.append(text[-MAX_CHARS:])
        self._size += len(self._chunks[-1])
        while self._size > MAX_CHARS and len(self._chunks) > 1:
            self._size -= len(self._chunks.pop(0))
            self._cut = True
        return len(text)

    def flush(self) -> None:
        """Do nothing. ``print`` needs it."""

    def line(self, text: str) -> None:
        """Add text in its own line."""
        if self._chunks and not self._chunks[-1].endswith("\n"):
            self.write("\n")
        self.write(f"{text}\n")

    async def __aenter__(self) -> Self:
        self._start = time.perf_counter()
        self._job = self.tinker.add_job(self.title, self.detail)
        if self.ctx.interaction is not None:
            # Interactions have to be answered in three seconds, and the code may block.
            await self._update(self._running())
        self._updater = asyncio.create_task(self._keep_updated())
        return self

    async def __aexit__(
        self,
        kind: type[BaseException] | None,
        error: BaseException | None,
        trace: TracebackType | None,
    ) -> bool:
        elapsed = time.perf_counter() - self._start
        self.tinker.jobs.pop(self._job.id, None)
        self._done.set()
        if isinstance(error, asyncio.CancelledError):
            if not self._job.stopped:
                self._updater.cancel()
                return False
            self._job.task.uncancel()
        await self._updater

        if self._job.stopped:
            status, color = "⏹️ Stopped", GRAY
        elif error is not None:
            if not isinstance(error, Exception):
                return False
            if isinstance(error, rcrd.commands.UsageError):
                self.line(str(error))
            else:
                self.line(format_error(error))
                self.language = "py"
            status, color = f"❌ {type(error).__name__}", RED
        else:
            status = self.status or ("❌ Failed" if self.failed else "✅ Done")
            color = RED if self.failed else GREEN
        output = Output(
            self.title,
            self.text.strip("\n"),
            language=self.language,
            status=f"{status} · {_duration(elapsed)}",
            color=color,
            filename=self.filename,
        )
        output = self.tinker.remember(output)
        # The end of a traceback is the part that says what happened.
        page = len(output.pages) - 1 if isinstance(error, Exception) else 0
        await self._update(output.render(page))
        return True

    def _running(self) -> list[Any]:
        text = self.tinker.redact(self.text[-6000:]).strip("\n")
        texts = [f"```{self.language}\n{paginate(text)[-1]}\n```"] if text else []
        footer = f"⏳ Running since <t:{int(self._job.started)}:R>"
        stop = button(
            f"stop:{self._job.id}", "Stop", "⏹️", style=rcrd.ButtonStyle.DANGER
        )
        return [card(self.title, *texts, footer=footer), rcrd.ActionRow([stop])]

    async def _update(self, components: list[Any]) -> None:
        if self._message is not None:
            try:
                await self._message.edit(
                    components=components,
                    flags=COMPONENTS_V2,
                    allowed_mentions=NO_PINGS,
                )
                return
            except rcrd.HTTPException as error:
                if error.status != 404:
                    raise
                # The message was deleted, so the output needs a new one.
        self._message = await send(self.ctx, *components)
        if self._message is None and self.ctx.interaction is not None:
            self._message = await self.ctx.interaction.original_response()

    async def _keep_updated(self) -> None:
        shown: str | None = None
        delay = FIRST_UPDATE
        while True:
            try:
                await asyncio.wait_for(self._done.wait(), delay)
                return
            except TimeoutError:
                delay = UPDATE_INTERVAL
            if (text := self.text) == shown:
                continue
            shown = text
            try:
                await self._update(self._running())
            except Exception:
                _log.warning("Could not update the output of tinker", exc_info=True)

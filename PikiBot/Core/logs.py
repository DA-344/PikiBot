"""
PikiBot Noncommercial License 1.1.0

(c) Copyright 2026-present, DA-344

The logs shown in the terminal.
"""

from __future__ import annotations

import logging
import os
import re
import sys
import time
from pathlib import Path
from typing import TextIO

import tqdm

__all__ = ("ColorFormatter", "TerminalHandler", "setup_logging")

RESET, BOLD, DIM = "\x1b[0m", "\x1b[1m", "\x1b[2m"
RED, YELLOW, CYAN = "\x1b[31m", "\x1b[33m", "\x1b[36m"

# The basic colors are used because they follow the theme of the terminal.
LEVELS = (
    (logging.CRITICAL, "FATAL", "\x1b[1;97;45m", BOLD + RED),
    (logging.ERROR, "ERROR", "\x1b[1;97;41m", RED),
    (logging.WARNING, "WARN", "\x1b[1;30;43m", YELLOW),
    (logging.INFO, "INFO", "\x1b[1;97;44m", ""),
    (logging.NOTSET, "DEBUG", "\x1b[97;100m", DIM),
)
# Red and yellow are only used for problems.
NAME_COLORS = tuple(f"\x1b[{code}m" for code in (32, 34, 35, 36, 92, 94, 95, 96))
NAME_WIDTH = 20

_VALUES = re.compile(r"'[^'\n]*'|(?<![\w.])\d+(?:\.\d+)*(?![\w.])")
_FRAME = re.compile(r'^\s*File "(?P<file>[^"]+)", line \d+')
_PLAIN = "%(asctime)s %(levelname)-8s %(name)s: %(message)s"
_ROOTS = (Path(__file__).resolve().parents[1], Path.cwd())


def _short_name(name: str) -> str:
    """Shorten the name of a logger, such as ``PikiBot.Modules.Economy.core.runtime``."""
    match name.split("."):
        case ["PikiBot", "Modules" | "Plugins", extension, *rest]:
            name = (
                extension if rest[-1:] in ([], ["main"]) else f"{extension}.{rest[-1]}"
            )
        case ["PikiBot", "Core", *rest] if rest:
            name = f"PikiBot.{rest[-1]}"
    return name if len(name) <= NAME_WIDTH else f"{name[: NAME_WIDTH - 1]}…"


def _is_own(file: str) -> bool:
    """Whether a file belongs to the bot, and not to a library."""
    path = Path(file)
    return "site-packages" not in path.parts and any(
        path.is_relative_to(root) for root in _ROOTS
    )


class ColorFormatter(logging.Formatter):
    """Formats logs in columns, with a color for each level and each part of the bot.

    The date is only shown when it changes. In tracebacks, the files of the bot stand out from the
    ones of the libraries.
    """

    def __init__(self) -> None:
        super().__init__()
        self._date = ""
        self._colors: dict[str, str] = {}

    def format(self, record: logging.LogRecord) -> str:
        _, label, badge, color = next(
            level for level in LEVELS if record.levelno >= level[0]
        )
        when = time.localtime(record.created)
        name = _short_name(record.name)
        family = name.partition(".")[0]
        # In order of appearance, so that they are different until there are too many.
        name_color = self._colors.setdefault(
            family, NAME_COLORS[len(self._colors) % len(NAME_COLORS)]
        )
        start = (
            f"{DIM}{time.strftime('%H:%M:%S', when)}{RESET} {badge} {label:<5} {RESET} "
            f"{name_color}{name:<{NAME_WIDTH}}{RESET} "
        )

        # Escape sequences in a message could change what the terminal shows.
        first, *rest = record.getMessage().replace("\x1b", "\\x1b").split("\n")
        lines = [start + self._message(first, color)]
        gutter = f"{color or DIM}{'│':>18}{RESET} "
        lines += [gutter + self._message(line, color) for line in rest]
        if record.exc_info:
            lines += [
                gutter + line
                for line in self._traceback(self.formatException(record.exc_info))
            ]
        if record.stack_info:
            lines += [gutter + line for line in self._traceback(record.stack_info)]

        date = time.strftime("%A, %d %B %Y", when)
        if date != self._date:
            self._date = date
            lines.insert(0, f"{DIM}──── {date} ────{RESET}")
        return "\n".join(lines)

    @staticmethod
    def _message(text: str, color: str) -> str:
        if color:
            return f"{color}{text}{RESET}"
        return _VALUES.sub(lambda match: f"{CYAN}{match[0]}{RESET}", text)

    @staticmethod
    def _traceback(text: str) -> list[str]:
        result: list[str] = []
        own = False
        for line in text.replace("\x1b", "\\x1b").split("\n"):
            if frame := _FRAME.match(line):
                own = _is_own(frame["file"])
                style = BOLD + CYAN if own else DIM
            elif line.startswith((" ", "\t")):
                style = "" if own else DIM
            elif not line or line.startswith(
                ("Traceback (", "Stack (", "The above exc", "During handling")
            ):
                style = DIM
            else:
                style = BOLD + RED
            result.append(f"{style}{line}{RESET}" if style else line)
        return result


class TerminalHandler(logging.StreamHandler[TextIO]):
    """Writes logs above the progress bars, instead of in the middle of them."""

    def emit(self, record: logging.LogRecord) -> None:
        try:
            tqdm.tqdm.write(self.format(record), file=self.stream)
            self.flush()
        except RecursionError:
            raise
        except Exception:
            self.handleError(record)


def _enable_windows_colors(stream: TextIO) -> bool:
    """Older Windows consoles only support colors if they are asked to."""
    if sys.platform != "win32":
        return True
    import ctypes
    import msvcrt
    from ctypes import wintypes

    kernel32 = ctypes.WinDLL("kernel32")
    kernel32.GetConsoleMode.argtypes = (
        wintypes.HANDLE,
        ctypes.POINTER(wintypes.DWORD),
    )
    kernel32.SetConsoleMode.argtypes = (wintypes.HANDLE, wintypes.DWORD)
    handle = msvcrt.get_osfhandle(stream.fileno())
    mode = wintypes.DWORD()
    if not kernel32.GetConsoleMode(handle, ctypes.byref(mode)):
        # It is a terminal that is not a Windows console, such as the one of Git Bash.
        return True
    # ENABLE_VIRTUAL_TERMINAL_PROCESSING
    return bool(kernel32.SetConsoleMode(handle, mode.value | 0x0004))


def _supports_color(stream: TextIO) -> bool:
    if os.environ.get("NO_COLOR"):
        return False
    try:
        # The lines and dots of the format have to be supported too.
        "│─…".encode(getattr(stream, "encoding", None) or "utf-8")
        if os.environ.get("FORCE_COLOR"):
            return True
        return stream.isatty() and _enable_windows_colors(stream)
    except (OSError, ValueError):
        return False


def setup_logging(
    level: int | str = logging.INFO,
    *,
    stream: TextIO | None = None,
    color: bool | None = None,
) -> None:
    """Show the logs in the terminal, with colors if it supports them.

    :meth:`PikiBot.run` and :meth:`PikiBot.start` already do this if logging was not configured.
    Calling it again replaces the previous configuration.

    Parameters
    ----------
    level: :class:`int` | :class:`str`
        The minimum level of the logs that are shown.
    stream: :class:`typing.TextIO` | :data:`None`
        Where the logs are written. Defaults to the standard error.
    color: :class:`bool` | :data:`None`
        Whether to use colors. By default they are used in terminals, but not in files. The
        ``NO_COLOR`` and ``FORCE_COLOR`` environment variables can change the default.
    """
    handler = TerminalHandler(stream or sys.stderr)
    if color is None:
        color = _supports_color(handler.stream)
    handler.setFormatter(ColorFormatter() if color else logging.Formatter(_PLAIN))

    root = logging.getLogger()
    for previous in root.handlers[:]:
        if isinstance(previous, TerminalHandler):
            root.removeHandler(previous)
    root.addHandler(handler)
    root.setLevel(level)

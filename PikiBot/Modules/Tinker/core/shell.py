"""
PikiBot Noncommercial License 1.1.0

(c) Copyright 2026-present, DA-344
"""

from __future__ import annotations

import asyncio
import codecs
import os
import re
import shlex
import shutil
import signal
import subprocess
import sys
from collections.abc import Callable
from typing import Any

__all__ = ("pip_command", "run_shell")

WINDOWS = sys.platform == "win32"
ANSI = re.compile(r"\x1b(?:\[[0-?]*[ -/]*[@-~]|\][^\x07]*\x07|[@-_])")


def _arguments(command: str) -> list[str]:
    if not WINDOWS:
        return [os.environ.get("SHELL") or "/bin/sh", "-c", command]
    shell = shutil.which("pwsh") or shutil.which("powershell")
    if shell is None:
        return ["cmd", "/c", command]
    # PowerShell uses the encoding of the console unless it is told otherwise.
    utf8 = "[Console]::OutputEncoding = [Text.Encoding]::UTF8\n"
    exit_code = "\nif (-not $?) { if ($LASTEXITCODE) { exit $LASTEXITCODE } exit 1 }"
    return [
        shell,
        "-NoProfile",
        "-NonInteractive",
        "-Command",
        utf8 + command + exit_code,
    ]


def pip_command(arguments: str) -> str:
    """The shell command that uses the pip of the environment the bot runs in."""
    if WINDOWS:
        return f"& '{sys.executable.replace("'", "''")}' -m pip {arguments}"
    return f"{shlex.quote(sys.executable)} -m pip {arguments}"


async def _kill(process: asyncio.subprocess.Process) -> None:
    """End a process and the ones it started."""
    if process.returncode is not None:
        return
    try:
        if sys.platform == "win32":
            killer = await asyncio.create_subprocess_exec(
                *("taskkill", "/T", "/F", "/PID", str(process.pid)),
                stdout=asyncio.subprocess.DEVNULL,
                stderr=asyncio.subprocess.DEVNULL,
            )
            await killer.wait()
        else:
            os.killpg(process.pid, signal.SIGKILL)
    except ProcessLookupError:
        pass
    await process.wait()


async def run_shell(command: str, write: Callable[[str], Any]) -> int:
    """Run a command in the shell of the system and return its exit code.

    ``write`` receives the output as it appears. The process ends if the task is cancelled.
    """
    options: dict[str, Any] = (
        {"creationflags": subprocess.CREATE_NO_WINDOW}
        if sys.platform == "win32"
        else {"start_new_session": True}
    )
    process = await asyncio.create_subprocess_exec(
        *_arguments(command),
        # Nobody can answer the questions of a program, so it should not wait for them.
        stdin=asyncio.subprocess.DEVNULL,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.STDOUT,
        **options,
    )
    assert process.stdout is not None
    decoder = codecs.getincrementaldecoder("utf-8")("replace")
    try:
        while chunk := await process.stdout.read(8192):
            write(ANSI.sub("", decoder.decode(chunk)).replace("\r\n", "\n"))
        return await process.wait()
    finally:
        await _kill(process)

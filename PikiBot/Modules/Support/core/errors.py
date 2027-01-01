"""
PikiBot Noncommercial License 1.1.0

(c) Copyright 2026-present, DA-344
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from .i18n import tr

__all__ = ("SupportError",)


class SupportError(Exception):
    """Something the user has to know.

    As a string it is always in English, which is how it is saved: the dashboard knows these texts, and
    translates them for each person. :meth:`translated` is what has to be shown in Discord. ::

        raise SupportError(N_("That person cannot see {channel}."), channel=f"<#{channel_id}>")

    A value can be another error, or a list of texts, which are translated too.
    """

    def __init__(self, message: str, /, **values: Any) -> None:
        self.message = message
        self.values = values
        super().__init__(self._write(str))

    def translated(self) -> str:
        """The message in the language of the server that is being answered."""
        return self._write(tr)

    def _write(self, translate: Callable[[str], str]) -> str:
        values = {}
        for name, value in self.values.items():
            if isinstance(value, SupportError):
                value = value._write(translate)
            elif isinstance(value, list):
                value = ", ".join(map(translate, value))
            values[name] = value
        text = translate(self.message)
        return text.format(**values) if values else text

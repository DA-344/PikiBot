"""The texts of the module, in the language of the server. Run ``make i18n-extract`` after changing one.

Skrix is a programming language, so it is the same for everybody: its keywords, its events, its variables
and the errors of its compiler are never translated. Nothing in the ``skrix`` folder uses this.
"""

from __future__ import annotations

from PikiBot.API import Texts

__all__ = ("tr",)

tr = Texts(__name__)

"""
PikiBot Noncommercial License 1.1.0

(c) Copyright 2026-present, DA-344
"""

from __future__ import annotations

import importlib
import logging
from dataclasses import dataclass
from functools import cache, cached_property
from pathlib import Path

import yaml

from PikiBot.Core.database import BaseModel
from PikiBot.Core.extension import ExtensionInfo

_log = logging.getLogger("alembic.env")

ROOT = Path(__file__).resolve().parents[1]


@dataclass(frozen=True)
class MigratedExtension:
    """A module or plugin, which has its own migrations and its own version table."""

    path: Path

    @property
    def kind(self) -> str:
        """``Modules`` or ``Plugins``."""
        return self.path.parent.name

    @property
    def name(self) -> str:
        return self.path.name

    @property
    def package(self) -> str:
        return f"PikiBot.{self.kind}.{self.name}"

    @cached_property
    def info(self) -> ExtensionInfo:
        with (self.path / "extension.yml").open(encoding="utf-8") as file:
            return ExtensionInfo.from_dict(yaml.safe_load(file))

    @property
    def migrations(self) -> Path:
        """The folder with the migrations, which can be changed in the ``extension.yml``."""
        return self.path / self.info.migrations

    @property
    def version_table(self) -> str:
        return f"alembic_version_{self.kind}_{self.name}".lower()

    def has_migrations(self) -> bool:
        return any(self.migrations.glob("*.py"))

    def models(self) -> list[Path]:
        """The ``models.py`` files of the extension."""
        return sorted(self.path.rglob("models.py"))


def discover() -> list[MigratedExtension]:
    """Find the installed extensions. Modules go first, as plugins may refer to their tables."""
    return [
        MigratedExtension(file.parent)
        for kind in ("Modules", "Plugins")
        for file in sorted((ROOT / kind).glob("*/extension.yml"))
    ]


@cache
def load_models() -> dict[str, str]:
    """Import the ``models.py`` files of every extension, which registers their tables.

    All of them are needed even to migrate one extension, as its tables may refer to others.

    Returns
    -------
    :class:`dict`[:class:`str`, :class:`str`]
        The package of the extension that defines each table.
    """
    owners: dict[str, str] = {}
    for extension in discover():
        missing = [
            name
            for name, dependency in extension.info.dependencies.items()
            if not dependency.is_satisfied()
        ]
        if missing:
            _log.warning(
                "Ignoring the models of %r, it needs these dependencies: %s",
                extension.name,
                ", ".join(missing),
            )
            continue
        for path in extension.models():
            parts = path.relative_to(ROOT.parent).with_suffix("").parts
            importlib.import_module(".".join(parts))
        # This is for the tables without a class. The rest are corrected below, because an
        # extension can also import the models of another one.
        for key in BaseModel.metadata.tables:
            owners.setdefault(key, extension.package)

    for mapper in BaseModel.registry.mappers:
        table = vars(mapper.class_).get("__table__")
        if table is not None:
            owners[table.key] = ".".join(mapper.class_.__module__.split(".")[:3])
    return owners

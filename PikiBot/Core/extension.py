"""
PikiBot Noncommercial License 1.1.0

(c) Copyright 2026-present, DA-344
"""

from __future__ import annotations

import importlib
import importlib.metadata
import importlib.util
import inspect
import logging
import pathlib
import sys
from collections.abc import Callable
from types import ModuleType
from typing import TYPE_CHECKING, Any

import yaml
from attr import dataclass, field
from packaging.specifiers import SpecifierSet
from packaging.utils import canonicalize_name
from packaging.version import Version

from .database import Database
from .i18n import Translator

if TYPE_CHECKING:
    from .bot import PikiBot as Bot

__all__ = (
    "AuthorInfo",
    "Dependency",
    "EntryPointLocation",
    "Extension",
    "ExtensionInfo",
    "LocalesInfo",
)

_log = logging.getLogger(__name__)


def _parse_folder(value: Any) -> str:
    """Validate a path that has to be a folder inside of the one of the extension."""
    path = pathlib.PurePosixPath(value) if isinstance(value, str) else None
    if (
        path is None
        or not path.parts
        or ".." in path.parts
        or pathlib.PureWindowsPath(path).anchor
    ):
        raise ValueError(
            f"{value!r} is not a valid folder, it must be a relative path inside of the extension."
        )
    return str(path)


async def _call_hook(hook: Callable[[Bot], Any], bot: Bot) -> None:
    result = hook(bot)
    if inspect.isawaitable(result):
        await result


@dataclass(init=True, frozen=True, repr=True, slots=True, kw_only=True)
class EntryPointLocation:
    """Names the module and lifecycle functions used by an extension.

    Attributes
    ----------
    module: :class:`str`
        Dotted import path containing the lifecycle functions.
    setup: :class:`str`
        Function called when the extension loads. It receives the bot as its argument.
    teardown: :class:`str` | :data:`None`
        Optional function called when the extension unloads. It receives the bot as its argument.
    """

    module: str
    setup: str
    teardown: str | None = None

    @classmethod
    def from_dict(cls, raw: dict[str, str], /) -> EntryPointLocation:
        return EntryPointLocation(
            module=raw["module"],
            setup=raw["setup"],
            teardown=raw.get("teardown"),
        )


@dataclass(init=True, frozen=True, repr=True, slots=True, kw_only=True)
class AuthorInfo:
    """Author metadata declared by an extension.

    Attributes
    ----------
    name: :class:`str`
        Display name of the author.
    email: :class:`str` | :data:`None`
        Optional contact address.
    extras: :class:`dict`[:class:`str`, :data:`Any`]
        Additional metadata not interpreted by PikiBot.
    """

    name: str
    email: str | None = None
    extras: dict[str, Any] = field(factory=dict)

    @classmethod
    def from_raw(cls, data: str | dict[str, Any], /) -> AuthorInfo:
        if isinstance(data, str):
            return AuthorInfo(name=data)
        else:
            return AuthorInfo(
                name=data["name"],
                email=data.get("email"),
                extras=data.get("extras", {}),
            )


@dataclass(init=True, frozen=True, repr=True, slots=True, kw_only=True)
class Dependency:
    """A package requirement that an extension needs to load.

    Attributes
    ----------
    name: :class:`str`
        Canonicalized package name.
    specifier: :class:`packaging.specifiers.SpecifierSet`
        Accepted package versions, using Python version-specifier syntax.

    Notes
    -----
    :meth:`is_satisfied` checks the installed distribution version against ``specifier``.
    """

    name: str
    specifier: SpecifierSet

    def is_satisfied(self) -> bool:
        """Whether the dependency requirement is satisfied.

        This method performs a heavy operation and should not be called by the
        end user but rather the API itself.
        """
        try:
            raw_version = importlib.metadata.version(self.name)
        except importlib.metadata.PackageNotFoundError:
            return False
        return Version(raw_version) in self.specifier

    @classmethod
    def from_data(cls, data: dict[str, str] | None) -> dict[str, Dependency]:
        if data:
            return {
                k: Dependency(
                    name=canonicalize_name(k),
                    specifier=SpecifierSet(v),
                )
                for k, v in data.items()
            }
        return {}


@dataclass(init=True, frozen=True, repr=True, slots=True, kw_only=True)
class LocalesInfo:
    """Where the translations of an extension are, and how they are used.

    In ``extension.yml`` it can be just the folder, or an object with these attributes as keys.

    Attributes
    ----------
    path: :class:`str`
        Folder with the translations, relative to the folder of the extension. Its files are
        ``<path>/<language>/LC_MESSAGES/<catalog>.po``. Defaults to ``locales``.
    catalog: :class:`str`
        Catalog used when a command or a text does not choose another one. Defaults to ``messages``.
    commands: :class:`bool`
        Whether the names, descriptions and help of the commands are translated. The commands that
        set ``localize`` decide by themselves. Defaults to ``True``.
    """

    path: str = "locales"
    catalog: str = "messages"
    commands: bool = True

    @classmethod
    def from_raw(cls, data: str | dict[str, Any] | None, /) -> LocalesInfo | None:
        if data is None:
            return None
        if isinstance(data, str):
            data = {"path": data}
        if not isinstance(data, dict):
            raise TypeError("locales must be a folder, or an object with its settings")
        if unknown := data.keys() - {"path", "catalog", "commands"}:
            raise ValueError(
                f"Unknown keys in locales: {', '.join(sorted(map(str, unknown)))}"
            )
        catalog, commands = data.get("catalog", "messages"), data.get("commands", True)
        if not isinstance(catalog, str) or not catalog or {"/", "\\"} & {*catalog}:
            raise ValueError(f"{catalog!r} is not a valid name for a catalog")
        if not isinstance(commands, bool):
            raise TypeError("locales.commands must be true or false")
        return LocalesInfo(
            path=_parse_folder(data.get("path", "locales")),
            catalog=catalog,
            commands=commands,
        )


@dataclass(init=True, frozen=True, repr=True, slots=True, kw_only=True)
class ExtensionInfo:
    """Parsed metadata that describes an extension and its entry point.

    Attributes
    ----------
    name: :class:`str`
        Unique extension name.
    description: :class:`str` | :data:`None`
        Optional summary shown in extension listings.
    version: :class:`packaging.version.Version`
        Extension release version.
    entrypoint: :class:`EntryPointLocation`
        Module and lifecycle function names.
    author: :class:`AuthorInfo`
        Author metadata.
    license: :class:`str` | :data:`None`
        Optional license identifier or text.
    dependencies: :class:`dict`[:class:`str`, :class:`Dependency`]
        Package requirements keyed by package name.
    migrations: :class:`str`
        Folder with the database migrations, relative to the folder of the extension.
        Defaults to ``migrations``.
    always_enabled: :class:`bool`
        Whether servers cannot turn the extension off in the dashboard.
    locales: :class:`LocalesInfo` | :data:`None`
        Where its translations are. Without it, the ones given to the bot are used.
    extras: :class:`dict`[:class:`str`, :data:`Any`]
        Additional metadata not interpreted by PikiBot.
    """

    name: str
    description: str | None = None
    version: Version
    entrypoint: EntryPointLocation
    author: AuthorInfo
    license: str | None = None
    dependencies: dict[str, Dependency] = field(factory=dict)
    migrations: str = "migrations"
    always_enabled: bool = False
    locales: LocalesInfo | None = None
    extras: dict[str, Any] = field(factory=dict)

    @classmethod
    def from_dict(cls, data: dict[str, Any], /) -> ExtensionInfo:
        if not isinstance(data, dict):
            raise TypeError(
                "Loaded YAML is not a dict. Please make sure it follows the proper definition structure."
            )

        try:
            ret = ExtensionInfo(
                name=data["name"],
                description=data.get("description"),
                version=Version(data["version"]),
                entrypoint=EntryPointLocation.from_dict(data["entrypoint"]),
                author=AuthorInfo.from_raw(data["author"]),
                license=data.get("license"),
                dependencies=Dependency.from_data(data.get("dependencies")),
                migrations=_parse_folder(data.get("migrations", "migrations")),
                always_enabled=data.get("always_enabled", False) is True,
                locales=LocalesInfo.from_raw(data.get("locales")),
                extras=data.get("extras", {}),
            )
        except KeyError as e:
            raise KeyError(
                "Missing required key from extension configuration file %r", e.args
            ) from e
        else:
            return ret


class Extension:
    """Loads, unloads, and reloads one module or plugin for a bot.

    Parameters
    ----------
    bot: :class:`PikiBot`
        Bot that owns the extension.
    ext_path: :class:`pathlib.Path`
        Directory containing the extension metadata and Python package.
    dist_info: :class:`str`
        Metadata filename, relative to ``ext_path``.

    Attributes
    ----------
    info: :class:`ExtensionInfo`
        Validated metadata parsed from the extension configuration file.
    translator: :class:`Translator` | :data:`None`
        Its own translations, if it has them and the bot uses i18n.

    Notes
    -----
    Dependencies are checked before the first load. Setup and teardown functions
    are called with the owning bot and may be synchronous or asynchronous.
    """

    def __init__(
        self,
        *,
        bot: Bot,
        ext_path: pathlib.Path,
        dist_info: str,
    ) -> None:
        self._bot: Bot = bot
        self._info_file: pathlib.Path = ext_path / dist_info
        self.info: ExtensionInfo = self._read_info()
        self.translator: Translator | None = None
        self._module: ModuleType | None = None
        self._resolved_name: str | None = None
        self._dependencies_satisfied: bool | None = None
        self._is_default: bool = ext_path.is_relative_to(bot.DEFAULT_MODULES_PATH)
        root = (
            bot.DEFAULT_MODULES_PATH if self._is_default else bot.DEFAULT_PLUGINS_PATH
        )
        self._ext_path: str = ext_path.relative_to(root).as_posix().replace("/", ".")
        self._parent: str = "Plugins" if not self._is_default else "Modules"

    def _read_info(self) -> ExtensionInfo:
        with self._info_file.open(mode="r", encoding="utf-8") as file:
            return ExtensionInfo.from_dict(yaml.safe_load(file))

    def _create_translator(self) -> Translator | None:
        locales = self.info.locales
        if locales is None or not self._bot.use_i18n:
            return None
        path = self._info_file.parent / locales.path
        if not path.is_dir():
            _log.warning(
                "The translations of extension %r are not in %s", self.info.name, path
            )
            return None
        translator = Translator(
            path=path,
            default_locale=self._bot.default_locale,
            default_domain=locales.catalog,
        )
        if translator.default_domain not in translator.available_domains:
            _log.warning(
                "No language of extension %r has the catalog %r",
                self.info.name,
                translator.default_domain,
            )
        return translator

    @property
    def _package(self) -> str:
        return f"PikiBot.{self._parent}.{self._ext_path}"

    @property
    def key(self) -> str:
        """The folder of the extension, such as ``Modules.Support``. It identifies it in the database."""
        return f"{self._parent}.{self._ext_path}"

    def contains(self, module: str, /) -> bool:
        """Whether a Python module, such as the ``__module__`` of a class, is part of the extension."""
        return f"{module}.".startswith(f"{self._package}.")

    def is_default(self) -> bool:
        """Whether the extension is a default module."""
        return self._is_default

    def is_loaded(self) -> bool:
        """Whether the extension has been loaded."""
        return self._module is not None and self._resolved_name is not None

    async def load(self) -> None:
        """Load the module and executes its entrypoint function."""
        await self._load(self._package)

    def check_dependencies(self, *, update_state: bool = False) -> bool:
        """Check whether the dependencies requirements are fullfiled.

        This should only be called manually when you want to force recheck the dependencies
        requirements.

        This operation is automatically done when loading the extension for the first time.

        Parameters
        ----------
        update_state: :class:`bool`
            Whether to update the inner state of deps fullfilment. This should be set to ``True`` if
            you want to force reload the state when, for example, you have installed a package that was not
            installed at the time the extension was first loaded.

        Returns
        -------
        :class:`bool`
            Whether the dependencies requirements are satisfied.
        """
        satisfied = True

        for name, dependency in self.info.dependencies.items():
            if not dependency.is_satisfied():
                _log.warning(
                    "Dependency %r (version specifier %r) for extension %r is not satisfied",
                    name,
                    dependency.specifier,
                    self.info.name,
                )
                satisfied = False
                break
            _log.debug(
                "Dependency %r (version version specifier %r) for extension %r SUCCESSFULLY satisfied",
                name,
                dependency.specifier,
                self.info.name,
            )

        if update_state:
            self._dependencies_satisfied = satisfied
        return satisfied

    def _require_dependencies(self) -> None:
        if self._dependencies_satisfied is None:
            self.check_dependencies(update_state=True)

        if self._dependencies_satisfied is False:
            raise RuntimeError(
                f"Could not load extension {self.info.name!r} because dependency issues were not resolved."
            )

    def _forget(self) -> None:
        """Remove every imported file of the extension, so that loading it reads them again."""
        self._module = None
        self._resolved_name = None
        self.translator = None
        self._bot.automations.forget(self.contains)
        Database.forget_models(self._package)
        for name in list(sys.modules):
            if self.contains(name):
                del sys.modules[name]
        # Files that were just created may not be found otherwise.
        importlib.invalidate_caches()

    async def _load(self, path: str, /) -> None:
        self._require_dependencies()
        self.translator = self._create_translator()

        self._resolved_name = name = importlib.util.resolve_name(
            f".{self.info.entrypoint.module}", path
        )
        spec = importlib.util.find_spec(name)
        if spec is None:
            self._forget()
            raise ModuleNotFoundError(f"Extension {name!r} was not found in {path!r}")

        self._module = ext = importlib.util.module_from_spec(spec)
        sys.modules[name] = ext

        try:
            spec.loader.exec_module(ext)  # ty: ignore[missing-union-attribute]
        except Exception as e:
            self._forget()
            raise RuntimeError(f"Extension {name!r} could not be loaded") from e

        try:
            setup_func = getattr(ext, self.info.entrypoint.setup)
        except AttributeError:
            self._forget()
            raise AttributeError(f"Setup function not found for extension {name!r}")

        try:
            await _call_hook(setup_func, self._bot)
        except Exception as e:
            await self._unload()
            raise RuntimeError(
                f"Extension {name!r} failed to load while setting up."
            ) from e

    async def unload(self) -> None:
        """Unloads the module and executes its teardown function."""
        await self._unload()

    async def _unload(self) -> None:
        if not (self._module and self._resolved_name):
            return

        if self.info.entrypoint.teardown:
            try:
                teardown_func = getattr(self._module, self.info.entrypoint.teardown)
            except AttributeError:
                pass
            else:
                try:
                    await _call_hook(teardown_func, self._bot)
                except Exception:
                    _log.exception(
                        "Teardown function in module %r failed", self._resolved_name
                    )

        self._forget()

    async def reload(self, *, force_dependency_check: bool = False) -> None:
        """Reload the extension with the current content of all of its files.

        This includes its submodules, its database models and its metadata. Objects that other
        extensions imported from it are not replaced, so those have to be reloaded too.

        The extension keeps running if its metadata is not valid or its dependencies are not
        installed. It stays unloaded if it fails to load.

        Use :meth:`PikiBot.reload_extension` if the bot manages the extension.

        Parameters
        ----------
        force_dependency_check: :class:`bool`
            Whether to forcefuly check the dependencies before loading the extension again, updating
            the inner state. This is always done if the dependencies in the metadata changed.
        """
        await self._reload(self._package, check_dependencies=force_dependency_check)

    async def _reload(self, path: str, /, *, check_dependencies: bool) -> None:
        previous, self.info = self.info, self._read_info()
        try:
            if check_dependencies or self.info.dependencies != previous.dependencies:
                self.check_dependencies(update_state=True)
            self._require_dependencies()
        except Exception:
            self.info = previous
            # The next attempt has to check them again.
            self._dependencies_satisfied = None
            raise

        await self._unload()
        await self._load(path)

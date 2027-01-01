"""
PikiBot Noncommercial License 1.1.0

(c) Copyright 2026-present, DA-344
"""

from __future__ import annotations

import asyncio
import io
import logging
import signal
from collections.abc import Callable, Iterable, Sequence
from contextlib import AbstractContextManager, redirect_stdout, suppress
from pathlib import Path
from typing import Any, Final

import rcrd
import tqdm
from rcrd.client import Prefix
from sqlalchemy.ext.asyncio import AsyncEngine

from .automations import SystemAutomations
from .bundle import PikiBundle
from .command import LocalizableMixin, PikiCommandTree, PikiGroup, lookup_context
from .context import Context
from .database import Database
from .errors import explain_error
from .events import direct_url
from .extension import Extension, ExtensionInfo
from .help import PikiCollapsibleHelpCommand, PikiHelpCommand
from .i18n import (
    CommandTranslator,
    CoreTranslator,
    TranslationContext,
    Translator,
    answering,
)
from .languages import GuildLanguages
from .logs import setup_logging
from .prefixes import GuildPrefixes
from .switches import (
    ModuleDisabled,
    ModuleSwitches,
    extension_key,
    guild_of,
    owner_of,
)

_log = logging.getLogger(__name__)

MISSING: Any = object()


class PikiBot(
    rcrd.Client[rcrd.Interaction, Context, PikiCommandTree, rcrd.MemoryCache]
):
    """Discord bot with PikiBot's command, extension, translation, and database support.

    Parameters
    ----------
    prefix: :class:`str` | :class:`Sequence`[:class:`str`] | :class:`Callable` | :data:`None`
        Prefix, prefixes, or callback that receives the message, used to invoke text commands.
        Each server can choose another one in the dashboard, see :attr:`prefixes`.
    description: :class:`str` | :data:`None`
        Bot description shown by help commands.
    intents: :class:`rcrd.Intents`
        Gateway events and data the bot requests from Discord.
    auto_load_default_modules: :class:`bool`
        Load built-in modules during :meth:`setup_hook`.
    auto_load_plugins: :class:`bool`
        Load plugins during :meth:`setup_hook`.
    use_i18n: :class:`bool`
        Use the translations of the modules and plugins that have them, and of ``locales_path``.
    default_locale: :class:`str`
        Language of the servers that did not choose one and whose language is not known, and
        fallback of the texts that are not translated.
    locales_path: :class:`pathlib.Path` | :data:`None`
        Directory with the catalogs for the commands that are not part of an extension, and for the
        extensions without ``locales`` in their ``extension.yml``.
    available_locales: :class:`Sequence`[:class:`str`] | :data:`None`
        Catalog locales to load. If omitted, locales are discovered from ``locales_path``.
    default_translator_domain: :class:`str`
        Gettext domain used when a command does not specify one.
    auto_load_translator_catalogs: :class:`bool`
        Load the catalogs of ``locales_path`` when the bot is created.
    global_catalog_validator: :class:`Callable` | :data:`None`
        Normalize Discord locale values to catalog names. It is rarely needed, because ``es-ES``
        already uses ``es`` if there is nothing more specific.
    global_domain_getter: :class:`Callable` | :data:`None`
        Select a gettext domain from a catalog and a :class:`TranslationContext`.
    tree_cls: :class:`type`
        Class of the tree that holds the commands.
    use_db: :class:`bool`
        Connect the supplied database engine during :meth:`setup_hook`.
    create_db_tables: :class:`bool`
        Create tables declared through :class:`BaseModel` during connection.
    engine: :class:`sqlalchemy.ext.asyncio.AsyncEngine` | :data:`None`
        Async engine to connect when ``use_db`` is true.
    use_db_events: :class:`bool`
        Listen to the changes made to the database, when it is PostgreSQL. See
        :attr:`Database.events`.
    db_events_url: :class:`str` | :data:`None`
        URL used to listen to them, which cannot go through a connection pooler. Defaults to the
        one of the engine.
    help_command: :class:`PikiHelpCommand` | :data:`None`
        Help command to install. Pass ``None`` to not have one.
    dashboard_url: :class:`str` | :data:`None`
        URL of the web dashboard, such as ``https://example.com``. The help command links to it.
    owner_id: :class:`int` | :data:`None`
        ID of the user who owns the bot. If no owners are given, they are fetched from Discord.
    owner_ids: :class:`Iterable`[:class:`int`]
        IDs of the users who own the bot.
    **kwargs: :data:`Any`
        Additional options passed to :class:`rcrd.Client`.

    Attributes
    ----------
    translator: :class:`Translator` | :data:`None`
        The translations in ``locales_path``, if ``use_i18n`` is enabled. The extensions can have
        their own, see :meth:`translate`.
    languages: :class:`GuildLanguages`
        The language that each server chose.
    database: :class:`type`[:class:`Database`]
        Database facade used by the bot.
    automations: :class:`SystemAutomations`
        The automations registered by modules and plugins.
    switches: :class:`ModuleSwitches`
        The modules and plugins that each server turned off.
    prefixes: :class:`GuildPrefixes`
        The prefix that each server chose.
    dashboard_url: :class:`str` | :data:`None`
        URL of the web dashboard, without a slash at the end.
    extensions: :class:`list`[:class:`Extension`]
        Loaded default modules and plugins.
    default_modules: :class:`list`[:class:`Extension`]
        Loaded built-in modules.
    plugins: :class:`list`[:class:`Extension`]
        Loaded third-party extensions.

    Notes
    -----
    Unless ``help_command`` is supplied, the bot installs a
    :class:`PikiCollapsibleHelpCommand`. When ``use_db`` is true, ``engine`` must be
    supplied before :meth:`setup_hook` runs.
    """

    DEFAULT_MODULES_PATH: Final[Path] = Path(__file__).parent.parent / "Modules"
    DEFAULT_PLUGINS_PATH: Final[Path] = Path(__file__).parent.parent / "Plugins"

    def __init__(
        self,
        *,
        prefix: Prefix = None,
        description: str | None = None,
        intents: rcrd.Intents | int,
        auto_load_default_modules: bool = True,
        auto_load_plugins: bool = True,
        default_locale: str = "en",
        locales_path: Path | None = None,
        available_locales: Sequence[str] | None = None,
        use_i18n: bool = True,
        default_translator_domain: str = "messages",
        auto_load_translator_catalogs: bool = True,
        global_catalog_validator: Callable[[str], str] | None = None,
        global_domain_getter: Callable[[str, TranslationContext], str | None]
        | None = None,
        tree_cls: type[PikiCommandTree] = PikiCommandTree,
        use_db: bool = False,
        create_db_tables: bool = True,
        engine: AsyncEngine | None = None,
        use_db_events: bool = True,
        db_events_url: str | None = None,
        help_command: PikiHelpCommand | None = MISSING,
        dashboard_url: str | None = None,
        owner_id: int | None = None,
        owner_ids: Iterable[int] = (),
        **kwargs: Any,
    ) -> None:
        self.auto_load_default_modules: bool = auto_load_default_modules
        self.auto_load_plugins: bool = auto_load_plugins

        self.use_i18n: bool = use_i18n
        self.default_locale: str = default_locale
        self._translator: Translator | None = None

        LocalizableMixin.GLOBAL_CATALOG_VALIDATOR = global_catalog_validator
        LocalizableMixin.GLOBAL_DOMAIN_GETTER = global_domain_getter
        LocalizableMixin.GLOBAL_LOCALIZE = True if use_i18n else None

        self.use_db: bool = use_db
        self._db_engine: AsyncEngine | None = engine
        self._create_db_tables: bool = create_db_tables
        self._use_db_events: bool = use_db_events
        self._db_events_url: str | None = db_events_url

        if use_i18n and locales_path is not None:
            self._translator = Translator(
                default_locale=default_locale,
                path=locales_path,
                default_domain=default_translator_domain,
                available_locales=available_locales,
                auto_load_catalogs=auto_load_translator_catalogs,
            )

        self._core_translator: CoreTranslator | None = (
            CoreTranslator(default_locale=default_locale, custom=self._translator)
            if use_i18n
            else None
        )

        self._languages = GuildLanguages(self)
        self._prefixes = GuildPrefixes(prefix)
        super().__init__(
            intents=intents,
            # Without one there are no text commands, so servers cannot choose it either.
            prefix=None if prefix is None else self._prefixes.resolve,
            **kwargs,
        )
        self._commands = tree_cls(self)
        if use_i18n:
            self._commands.translator = CommandTranslator(self)
        self.description: str | None = description
        self.dashboard_url: str | None = (dashboard_url or "").rstrip("/") or None

        self._extensions: dict[str, Extension] = {}
        self._automations = SystemAutomations()
        self._switches = ModuleSwitches(self)
        self.check(self._check_module)

        # Not in _owner_ids, which rcrd clears each time the bot logs in.
        self._chosen_owner_ids: frozenset[int] = frozenset(owner_ids)
        if owner_id is not None:
            self._chosen_owner_ids |= {owner_id}
        self._token: str | None = None

        self._help_command: PikiHelpCommand | None = None
        self.help_command = (
            PikiCollapsibleHelpCommand() if help_command is MISSING else help_command
        )

        self.event(self.on_setup)

    @property
    def translator(self) -> Translator | None:
        """Returns the translator instance associated with the bot, if applicable."""
        return self._translator

    @property
    def languages(self) -> GuildLanguages:
        """Returns the language that each server chose."""
        return self._languages

    @property
    def available_locales(self) -> tuple[str, ...]:
        """The default language, and the ones that something is translated to."""
        translators = (
            self._core_translator,
            self._translator,
            *(ext.translator for ext in self.extensions),
        )
        found = {
            locale.replace("_", "-")
            for translator in translators
            if translator is not None
            for locale in translator.available_locales
        }
        return (self.default_locale, *sorted(found - {self.default_locale}))

    def find_extension(self, module: str | None) -> Extension | None:
        """Return the loaded extension that a Python module is part of.

        Parameters
        ----------
        module: :class:`str` | :data:`None`
            The import name of any of its files, such as ``__name__``, or its
            :attr:`Extension.key`.
        """
        key = extension_key(module) or module
        return next((ext for ext in self._extensions.values() if ext.key == key), None)

    def translator_for(self, module: str | None) -> Translator | None:
        """Return the translations of an extension, or the ones of the bot if it has none.

        The parameter is the one of :meth:`find_extension`. The files of ``PikiBot.Core``, such as
        the one of the help command, have their own translations.
        """
        if module is not None and module.startswith("PikiBot.Core."):
            return self._core_translator
        extension = self.find_extension(module)
        if extension is not None and extension.info.locales is not None:
            return extension.translator
        return self._translator

    async def translate(
        self,
        object: Any,
        module: str | None,
        *,
        guild_id: int | None = None,
        locale: str | None = None,
        domain: str | None = None,
    ) -> Any:
        """Translate something with the translations of a module or plugin.

        This is for what is not a command, such as a loop or a button. Commands can use
        :meth:`Context.translate`::

            text = await bot.translate("The giveaway ended", __name__, guild_id=guild_id)

        Parameters
        ----------
        object: Any
            A string, an embed, a component, or a list of components.
        module: :class:`str` | :data:`None`
            The import name of any file of the extension, such as ``__name__``.
        guild_id: :class:`int` | :data:`None`
            The server whose language is used.
        locale: :class:`str` | :data:`None`
            The language to use instead of the one of the server.
        domain: :class:`str` | :data:`None`
            The catalog. If omitted, the one set in ``extension.yml`` is used.

        Returns
        -------
        Any
            The translated object, or the same one if there are no translations.
        """
        translator = self.translator_for(module)
        if translator is None:
            return object
        locale = locale or await self.languages.resolve(guild_id)
        validator = LocalizableMixin.GLOBAL_CATALOG_VALIDATOR
        if validator is not None:
            locale = validator(locale)
        return await translator.translate_object(object, locale, domain=domain)

    def use_locale(self, locale: str | None) -> AbstractContextManager[None]:
        """Set the language that :class:`Texts` uses in the current task.

        It is already set while a command, a button or a form is answered. This is for the rest::

            with bot.use_locale(await bot.languages.resolve(guild_id)):
                await channel.send(tr("The giveaway ended"))

        With ``None``, texts are not translated, such as the ones that are read by other programs.
        """
        return answering(self, locale)

    @property
    def database(self) -> type[Database]:
        """Returns the database instance associated with the bot."""
        return Database

    @property
    def automations(self) -> SystemAutomations:
        """Returns where modules and plugins register their automations."""
        return self._automations

    @property
    def switches(self) -> ModuleSwitches:
        """Returns which modules and plugins each server turned off."""
        return self._switches

    @property
    def prefixes(self) -> GuildPrefixes:
        """Returns the prefix that each server chose."""
        return self._prefixes

    @property
    def extensions(self) -> list[Extension]:
        """Returns a list of currently loaded extensions."""
        return list(self._extensions.values())

    @property
    def default_modules(self) -> list[Extension]:
        """Returns a list of currently loaded default modules."""
        return [ext for ext in self._extensions.values() if ext.is_default()]

    @property
    def plugins(self) -> list[Extension]:
        """Returns a list of currently loaded plugins."""
        return [ext for ext in self._extensions.values() if not ext.is_default()]

    @property
    def bundles(self) -> dict[str, rcrd.Bundle]:
        """Returns the bundles that have commands in the bot, mapped by name."""
        bundles: dict[str, rcrd.Bundle] = {}
        for command in self.commands.walk():
            if (bundle := command.bundle) is not None:
                bundles[getattr(bundle, "name", type(bundle).__name__)] = bundle
        return bundles

    @property
    def help_command(self) -> PikiHelpCommand | None:
        """The help command of the bot. It can be replaced, or removed with ``None``."""
        return self._help_command

    @help_command.setter
    def help_command(self, value: PikiHelpCommand | None) -> None:
        if self._help_command is not None:
            self._help_command.remove_from_bot(self)
        self._help_command = value
        if value is not None:
            value.add_to_bot(self)

    async def on_setup(self, _: rcrd.Client) -> None:
        await self.setup_hook()

    async def setup_hook(self) -> None:
        """Called once after logging in, before connecting to the gateway."""
        if self.auto_load_default_modules:
            await self.load_default_modules()

        if self.auto_load_plugins:
            await self.load_plugins()

        if self.use_db:
            if not self._db_engine:
                raise RuntimeError("Database engine not provided.")
            await Database.connect(
                self._db_engine, create_tables=self._create_db_tables
            )
            if (
                self._use_db_events
                and Database.is_initialized()
                and self._db_engine.dialect.name == "postgresql"
            ):
                Database.events.start(
                    self._db_events_url or direct_url(self._db_engine.url)
                )

    def run(self, token: str, *, log_level: int | None = logging.INFO) -> None:
        """Run the bot until it is closed or interrupted.

        Parameters
        ----------
        token: :class:`str`
            The bot token.
        log_level: :class:`int` | :data:`None`
            The level of the logs shown in the terminal. Pass ``None`` to not set them up. This is
            ignored if logging was already configured, such as with :func:`setup_logging`.
        """
        try:
            asyncio.run(self.start(token, log_level=log_level))
        except KeyboardInterrupt:
            pass

    async def start(self, token: str, *, log_level: int | None = logging.INFO) -> None:
        """Log in and connect to Discord, inside of a running event loop.

        The parameters are the ones of :meth:`run`.
        """
        if log_level is not None and not logging.getLogger().handlers:
            setup_logging(log_level)

        # This is how servers stop or restart a process. By default it ends immediately, without
        # closing the bot, so the modules could not store anything.
        loop, task, terminated = (
            asyncio.get_running_loop(),
            asyncio.current_task(),
            False,
        )

        def terminate() -> None:
            nonlocal terminated
            if not terminated and task is not None:
                terminated = True
                task.cancel()

        # Windows does not have it, and only the main thread can receive it.
        with suppress(NotImplementedError, RuntimeError, ValueError):
            loop.add_signal_handler(signal.SIGTERM, terminate)
        try:
            await super().start(token)
        except asyncio.CancelledError:
            if not terminated:
                raise
            _log.info("The bot was closed because the process was asked to stop")
        finally:
            with suppress(NotImplementedError, RuntimeError, ValueError):
                loop.remove_signal_handler(signal.SIGTERM)

    async def login(self, token: str) -> None:
        self._token = token
        await super().login(token)

    async def close(self) -> None:
        for name in reversed(tuple(self._extensions)):
            await self._unload_extension(name)
        try:
            await super().close()
        finally:
            if self.use_db:
                await Database.close()

    async def fetch_owner_ids(self) -> frozenset[int]:
        """Return the IDs of the users who own the bot, which :meth:`is_owner` uses.

        If no owners were given to the bot, they are fetched from its application the first time.
        This includes the administrators and developers of its team.
        """
        return self._chosen_owner_ids or await super().fetch_owner_ids()

    async def _run_text(self, message: rcrd.Message) -> None:
        # rcrd resolves prefix commands by their registered (source) names.
        # The tree uses this context to try the localized names too.
        locale = await self.languages.resolve(message.guild_id)
        with lookup_context(self.get_context(message)), self.use_locale(locale):
            await super()._run_text(message)

    # -- modules that are turned off

    async def _check_module(self, ctx: Context) -> bool:
        # The help command uses the checks too, so it does not show these commands.
        if ctx.command is not None:
            await self._require_module(ctx.guild_id, ctx.command)
        return True

    async def _require_module(
        self, guild_id: int | None, item: rcrd.commands.CommandNode | Any
    ) -> None:
        """Raise :exc:`ModuleDisabled` if a command or a listener cannot be used in a server."""
        module = owner_of(
            getattr(item, "callback", None), getattr(item, "bundle", None)
        )
        if module is not None and not await self.switches.is_enabled(guild_id, module):
            raise ModuleDisabled(self.switches.title(module), module)

    async def _run_handler(
        self, event: str, handler: Callable[[Any], Any], payload: Any
    ) -> None:
        # Every listener goes through here. For commands, buttons and forms, the handler is a
        # method of rcrd that finds which one it is.
        module = owner_of(handler)
        if isinstance(payload, rcrd.Interaction):
            # The contexts cannot wait for the database, so it is read before.
            await self.languages.get(payload.guild_id)
            with self.use_locale(self.languages.of_interaction(payload)):
                await self._run_enabled(event, handler, payload, module)
        else:
            await self._run_enabled(event, handler, payload, module)

    async def _run_enabled(
        self,
        event: str,
        handler: Callable[[Any], Any],
        payload: Any,
        module: str | None,
    ) -> None:
        if module is None or await self.switches.is_enabled(guild_of(payload), module):
            await super()._run_handler(event, handler, payload)

    async def _run_component(self, interaction: rcrd.Interaction) -> None:
        data, custom_id = interaction.data, interaction.custom_id
        if data is not None and custom_id is not None:
            for listener in tuple(self._component_listeners):
                if listener.match(custom_id, data.component_type) is not None:
                    if not await self._can_answer(interaction, listener):
                        return
                    break
        await super()._run_component(interaction)

    async def _run_modal(self, interaction: rcrd.Interaction) -> None:
        if interaction.custom_id is not None:
            for listener in tuple(self._modal_listeners):
                if listener.match(interaction.custom_id) is not None:
                    if not await self._can_answer(interaction, listener):
                        return
                    break
        await super()._run_modal(interaction)

    async def _can_answer(self, interaction: rcrd.Interaction, listener: Any) -> bool:
        """Whether a button or a form works. If not, whoever used it is told."""
        try:
            await self._require_module(interaction.guild_id, listener)
        except ModuleDisabled as error:
            await interaction.respond(f"❌ {explain_error(error)}", ephemeral=True)
            return False
        return True

    def clear_commands_translation_cache(self) -> None:
        """Clear all command's translations cache."""
        for cmd in self.commands.walk():
            nodes = [cmd]
            if isinstance(cmd, PikiGroup) and cmd.callback_command is not None:
                nodes.append(cmd.callback_command)
            for node in nodes:
                if isinstance(node, LocalizableMixin):
                    node.get_localized.cache_clear()
                    node.clear_localization_cache()
        for bundle in self.bundles.values():
            if isinstance(bundle, PikiBundle):
                bundle.clear_localization_cache()

    async def load_default_modules(
        self, *, check: Callable[[ExtensionInfo], bool] | None = None
    ) -> None:
        """Load the default modules into the bot.

        Parameters
        ----------
        check: Callable[[:class:`ExtensionInfo`], :class:`bool`] | :data:`None`
            A callable that is called per extension and may return a truthy or falsey value denoting
            whether the extension should be loaded. This is useful to load extensions that only meet
            certain criteria.

        Raises
        ------
        FileNotFoundError
            If the default modules path does not exist.
        """
        path = self.DEFAULT_MODULES_PATH

        if not path.exists():
            raise FileNotFoundError(f"Default Modules path {path!r} does not exist.")

        await self._load_folders(
            path, desc="Loading default modules", unit="module", check=check
        )

    async def load_plugins(
        self, *, check: Callable[[ExtensionInfo], bool] | None = None
    ) -> None:
        """Load the third-party plugins into the bot.

        Parameters
        ----------
        check: Callable[[:class:`ExtensionInfo`], :class:`bool`] | :data:`None`
            A callable that is called per extension and may return a truthy or falsey value denoting
            whether the extension should be loaded. This is useful to load extensions that only meet
            certain criteria.

        Raises
        ------
        FileNotFoundError
            If the plugins path does not exist.
        """
        path = self.DEFAULT_PLUGINS_PATH

        if not path.exists():
            raise FileNotFoundError(f"Plugins path {path!r} does not exist.")

        await self._load_folders(
            path, desc="Loading plugins", unit="plugin", check=check
        )

    async def _load_folders(
        self,
        path: Path,
        *,
        desc: str,
        unit: str,
        check: Callable[[ExtensionInfo], bool] | None,
    ) -> None:
        def should_load(info: ExtensionInfo) -> bool:
            if check is not None and not check(info):
                return False
            # The dependencies of modules are optional, so a module that is not going to be
            # used does not prevent the bot from starting.
            missing = [
                name
                for name, dependency in info.dependencies.items()
                if not dependency.is_satisfied()
            ]
            if missing:
                _log.warning(
                    "Extension %r needs these dependencies to be loaded: %s",
                    info.name,
                    ", ".join(missing),
                )
            return not missing

        objs = [
            obj
            for obj in sorted(path.iterdir())
            if obj.is_dir() and obj.name != "__pycache__"
        ]

        with tqdm.tqdm(total=len(objs), desc=desc, unit=unit) as pbar:
            for obj in objs:
                pbar.set_postfix_str(f"Loading {obj.name}")

                buffer = io.StringIO()
                with redirect_stdout(buffer):
                    await self.load_extension(obj, check=should_load)

                if output := buffer.getvalue():
                    pbar.write(output)
                pbar.update(1)

    async def load_extension(
        self, path: Path, *, check: Callable[[ExtensionInfo], bool] | None = None
    ) -> None:
        """Load an extension from the given path.

        This path should point to a folder with a valid ``extension.yml`` file present
        at its root.

        Parameters
        ----------
        path: :class:`pathlib.Path`
            The path to the extension folder.

        Raises
        ------
        FileNotFoundError
            If the extension folder does not contain an ``extension.yml`` file.
        ImportError
            If the extension could not be loaded, such as when its dependencies are missing.
        """
        dist_info = path / "extension.yml"

        if not dist_info.exists():
            raise FileNotFoundError(f"Extension file {dist_info!r} does not exist.")

        extension = Extension(bot=self, ext_path=path, dist_info="extension.yml")
        if check and not check(extension.info):
            _log.info(
                f"Extension {extension.info.name!r} at {path!r} was skipped because it did not meet the check."
            )
            return

        try:
            await extension.load()
        except Exception as e:
            raise ImportError(
                f"Failed to load extension {extension.info.name!r} at {path!r}"
            ) from e
        else:
            self._extensions[extension.info.name] = extension
            try:
                await self._create_missing_tables(extension)
            except Exception as e:
                await self.unload_extension(extension.info.name)
                raise ImportError(
                    f"Failed to create the tables of extension {extension.info.name!r}"
                ) from e
            self._extensions_changed()

    async def _create_missing_tables(self, extension: Extension) -> None:
        # The tables of the extensions that load before connecting are created by the connection.
        if not self._create_db_tables or not Database.is_initialized():
            return
        try:
            created = await Database.create_tables()
        except Exception:
            # It cannot work without them.
            await extension.unload()
            raise
        if created:
            # It may have needed them while it was loading.
            await extension.reload()

    async def reload_extension(
        self, name: str, *, force_dependency_check: bool = False
    ) -> None:
        """Reload every file of a loaded extension, including its models and its metadata.

        New tables are created in the database, but changes to existing ones are not applied.
        Commands have to be synced if the ones registered on Discord changed.

        Parameters
        ----------
        name: :class:`str`
            The name of the extension to reload.
        force_dependency_check: :class:`bool`
            Whether to check again that its dependencies are installed.

        Raises
        ------
        ValueError
            The extension is not loaded.
        ImportError
            The extension could not be loaded again. See :meth:`Extension.reload` for when it
            stays loaded.
        """
        extension = self._extensions.get(name)
        if extension is None:
            raise ValueError(f"Extension {name!r} is not loaded")

        try:
            await extension.reload(force_dependency_check=force_dependency_check)
            await self._create_missing_tables(extension)
        except Exception as e:
            if not extension.is_loaded():
                self._extensions.pop(name, None)
            raise ImportError(f"Failed to reload extension {name!r}") from e

        if extension.info.name != name:
            # The order is kept because extensions are unloaded from last to first.
            self._extensions = {
                item.info.name: item for item in self._extensions.values()
            }
        self._extensions_changed()

    async def unload_extension(self, name: str) -> None:
        """Unload an extension by its name.

        Parameters
        ----------
        name: :class:`str`
            The name of the extension to unload.
        """
        await self._unload_extension(name)
        self._extensions_changed()

    def _extensions_changed(self) -> None:
        # The commands that were reloaded could be in the cache.
        self.clear_commands_translation_cache()
        self.switches.extensions_changed()

    async def _unload_extension(self, name: str) -> None:
        extension = self._extensions.pop(name, None)
        if extension is None:
            return

        try:
            await extension.unload()
        except Exception as e:
            _log.error(f"Failed to unload extension {name!r}", exc_info=e)

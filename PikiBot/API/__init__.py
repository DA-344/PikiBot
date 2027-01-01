"""Apache License 2.0

Copyright (c) 2026-present DA-344 (aka Developer Anonymous)

Licensed under the Apache License, Version 2.0 (the "License");
you may not use this file except in compliance with the License.
You may obtain a copy of the License at

    http://www.apache.org/licenses/LICENSE-2.0

Unless required by applicable law or agreed to in writing, software
distributed under the License is distributed on an "AS IS" BASIS,
WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
See the License for the specific language governing permissions and
limitations under the License.
"""

# these exports are the only ones under the Apache License as explained in
# the LICENSE file. No permission over Core or related is granted.

from __future__ import annotations

from collections.abc import Callable
from functools import partial
from typing import TYPE_CHECKING, Any, overload

from PikiBot.Core.automations import (
    AutomationEvent,
    AutomationMember,
    AutomationSignal,
    EventVariable,
    SystemAutomation,
    SystemAutomations,
)
from PikiBot.Core.bot import PikiBot
from PikiBot.Core.bundle import PikiBundle
from PikiBot.Core.cache import GuildCache
from PikiBot.Core.command import (
    PikiCommand,
    PikiCommandTree,
    PikiContextMenu,
    PikiDuet,
    PikiGroup,
    PikiPrefixCommand,
    command,
    context_menu,
    duet,
    group,
    prefix_command,
)
from PikiBot.Core.context import Context
from PikiBot.Core.database import BaseModel, Database
from PikiBot.Core.docs import describe_commands
from PikiBot.Core.errors import explain_error
from PikiBot.Core.events import DatabaseEvent, DatabaseEvents
from PikiBot.Core.extension import (
    AuthorInfo,
    Dependency,
    EntryPointLocation,
    Extension,
    ExtensionInfo,
    LocalesInfo,
)
from PikiBot.Core.help import (
    PikiCollapsibleHelpCommand,
    PikiDefaultHelpCommand,
    PikiHelpCommand,
    PikiMinimalHelpCommand,
)
from PikiBot.Core.i18n import (
    N_,
    Texts,
    TranslationContext,
    TranslationContextLocation,
    Translator,
)
from PikiBot.Core.languages import GuildLanguages
from PikiBot.Core.logs import setup_logging
from PikiBot.Core.permissions import ELEVATED_PERMISSIONS
from PikiBot.Core.prefixes import GuildPrefixes
from PikiBot.Core.switches import ModuleDisabled, ModuleSwitches, ignores_switch
from PikiBot.Migrations.events import notify_changes, stop_notifying_changes

if TYPE_CHECKING:
    from ty_extensions import Intersection

    type DBModelInter[C] = Intersection[C, BaseModel]
    # The callable keeps the decorated class when instantiating: BaseModel's ``__init__`` is the only
    # one accepting column kwargs, so without it ``Model(...)`` would be inferred as a bare BaseModel.
    type DBModelType[C] = Intersection[
        type[DBModelInter[C]], Callable[..., DBModelInter[C]]
    ]


type Bot = PikiBot
"""An alias for :class:`PikiBot`."""

__all__ = (
    "ELEVATED_PERMISSIONS",
    "N_",
    "AuthorInfo",
    "AutomationEvent",
    "AutomationMember",
    "AutomationSignal",
    "BaseModel",
    "Bot",
    "Context",
    "Database",
    "DatabaseEvent",
    "DatabaseEvents",
    "Dependency",
    "EntryPointLocation",
    "EventVariable",
    "Extension",
    "ExtensionInfo",
    "GuildCache",
    "GuildLanguages",
    "GuildPrefixes",
    "LocalesInfo",
    "ModuleDisabled",
    "ModuleSwitches",
    "PikiBot",
    "PikiBundle",
    "PikiCollapsibleHelpCommand",
    "PikiCommand",
    "PikiCommandTree",
    "PikiContextMenu",
    "PikiDefaultHelpCommand",
    "PikiDuet",
    "PikiGroup",
    "PikiHelpCommand",
    "PikiMinimalHelpCommand",
    "PikiPrefixCommand",
    "SystemAutomation",
    "SystemAutomations",
    "Texts",
    "TranslationContext",
    "TranslationContextLocation",
    "Translator",
    "command",
    "context_menu",
    "database_model",
    "describe_commands",
    "duet",
    "explain_error",
    "group",
    "ignores_switch",
    "notify_changes",
    "prefix_command",
    "setup_logging",
    "stop_notifying_changes",
)


@overload
def database_model[T](cls: type[T]) -> DBModelType[T]: ...


@overload
def database_model[T](
    cls: None = None,
    *,
    table_name: str | None = None,
    abstract: bool = False,
) -> Callable[[type[T]], DBModelType[T]]: ...


def database_model[T](
    cls: type[T] | None = None,
    *,
    table_name: str | None = None,
    abstract: bool = False,
) -> Any:
    """A decorator that generates a :class:`BaseModel` subclass automatically and assigns it
    to the decorated class.

    The return type is a ``ty`` type of ``Intersection[T, BaseModel]`` where ``T`` is the decorated
    class.

    This is just a shortcut for doing ::

        class MyModel(BaseModel):
            __tablename__ = table_name or cls.__name__.lower()
            __abstract__ = abstract

    Parameters
    ----------
    table_name: :class:`str` | :data:`None`
        The table name to assign to this model. If ``None``, defaults to the lowered class name.
    abstract: :class:`bool`
        Whether the model should be flagged as abstract.
    """
    if cls is None:
        kwgs = {}
        if table_name is not None:
            kwgs["__tablename__"] = table_name
        if abstract:
            kwgs["__abstract__"] = True
        func = partial(_convert_cls, **kwgs)
        return func
    else:
        return _convert_cls(cls)


def _convert_cls[T](cls: type[T], **options: Any) -> type[T]:
    if issubclass(cls, BaseModel):
        return cls

    ns = {
        key: value
        for key, value in vars(cls).items()
        if key not in ("__dict__", "__weakref__")
    }
    ns["__module__"] = cls.__module__
    ns.update(options)
    return type(  # ty: ignore[invalid-explicit-return]
        cls.__name__,
        (BaseModel,),
        ns,
    )

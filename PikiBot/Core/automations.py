"""
PikiBot Noncommercial License 1.1.0

(c) Copyright 2026-present, DA-344
"""

from __future__ import annotations

import inspect
import re
import sys
from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass
from typing import Any, Protocol

import rcrd

__all__ = (
    "AutomationEvent",
    "AutomationMember",
    "AutomationSignal",
    "EventVariable",
    "SystemAutomation",
    "SystemAutomations",
)

_EXTENSION = re.compile(r"PikiBot\.((?:Modules|Plugins)\.[^.]+)(?:\.|$)")
_EVENT = re.compile(r"[a-z][a-z0-9]*( [a-z][a-z0-9]*)*")
_VARIABLE = re.compile(r"([a-z][a-z0-9_]*)::[a-z][a-z0-9_]*")
_BUILT_IN = frozenset(
    {"message create", "message update", "member join", "member leave"}
)
_RESERVED = frozenset({"event", "guild", "channel", "member", "message"})


def _extension(module: str | None) -> str:
    found = _EXTENSION.match(module or "")
    if found is None:
        raise ValueError("Only the code of a module or a plugin can register it.")
    return found[1]


@dataclass(frozen=True, slots=True)
class EventVariable:
    """Something that the automations can read in an event.

    Attributes
    ----------
    label: :class:`str`
        What it is, for the people who use the dashboard.
    example: :class:`str` | :class:`int` | :class:`float` | :class:`bool`
        A value for the preview of the dashboard. The real ones must have the same type.
    """

    label: str
    example: str | float | bool

    def accepts(self, value: object) -> bool:
        if type(self.example) is float:
            return type(value) in (int, float)
        return type(value) is type(self.example)


@dataclass(frozen=True, slots=True)
class AutomationMember:
    """Who an event is about, for when there is not a member or a user of rcrd."""

    id: int
    name: str
    display_name: str


@dataclass(frozen=True, slots=True, eq=False)
class AutomationEvent:
    """An event that an extension added to the automations.

    Attributes
    ----------
    name: :class:`str`
        What the code of the automations uses, such as ``song play``.
    label: :class:`str`
        What the dashboard shows, such as ``A song starts``.
    variables: :class:`dict`[:class:`str`, :class:`EventVariable`]
        What the automations can read, such as ``song::title``.
    member: :class:`bool`
        Whether it is about someone, so the automations can use ``member``.
    extension: :class:`str`
        Folder of the extension that registered it, such as ``Plugins.Music``.
    """

    name: str
    label: str
    variables: Mapping[str, EventVariable]
    member: bool
    extension: str

    @property
    def module(self) -> str:
        """Import name of the package of the extension."""
        return f"PikiBot.{self.extension}"


@dataclass(frozen=True, slots=True)
class AutomationSignal:
    """What a system automation tells to the extension that registered it.

    Attributes
    ----------
    event: :class:`str`
        Name of the event, such as ``member leave``.
    guild_id: :class:`int`
        ID of the server where it happened.
    data: :class:`dict`[:class:`str`, :data:`Any`]
        The arguments that the automation gave to ``notify``.
    values: :class:`dict`[:class:`str`, :data:`Any`]
        Everything the automation could read: ``event``, ``guild``, ``channel``, ``member`` and
        ``message``. The last ones are ``None`` if the event does not have them.
    """

    event: str
    guild_id: int
    data: dict[str, Any]
    values: dict[str, Any]


type AutomationCallback = Callable[[AutomationSignal], Awaitable[None]]


@dataclass(frozen=True, slots=True, eq=False)
class SystemAutomation:
    """An automation that belongs to an extension instead of to a server.

    Attributes
    ----------
    source: :class:`str`
        Its Skrix code.
    callback: :class:`Callable`
        Coroutine function that receives an :class:`AutomationSignal`.
    extension: :class:`str`
        Folder of the extension that registered it, such as ``Plugins.Music``.
    """

    source: str
    callback: AutomationCallback
    extension: str

    @property
    def module(self) -> str:
        """Import name of the package of the extension."""
        return f"PikiBot.{self.extension}"


class _Runner(Protocol):
    def add_system(self, automation: SystemAutomation, /) -> None: ...

    def remove_system(self, automation: SystemAutomation, /) -> None: ...

    def add_event(self, event: AutomationEvent, /) -> None: ...

    def remove_event(self, event: AutomationEvent, /) -> None: ...

    def dispatch_event(
        self, event: AutomationEvent, guild_id: int, values: dict[str, Any], /
    ) -> None: ...


class SystemAutomations:
    """The automations that modules and plugins register, available as :attr:`PikiBot.automations`.

    They react to the same events as the ones of the servers, but they cannot send messages: all
    they can do is call ``notify``, which runs the callback given when registering them. They work
    in every server, nobody can edit them, and each server can disable them in the dashboard.

    Extensions can also add their own events with :meth:`register_event`, and the automations of
    the servers, which can send messages, react to them too.

    The Automations module runs them. Registering one while that module is not loaded is allowed,
    and it starts working if the module is loaded later.
    """

    def __init__(self) -> None:
        self._automations: list[SystemAutomation] = []
        self._events: dict[str, AutomationEvent] = {}
        self._runner: _Runner | None = None

    @property
    def loaded(self) -> bool:
        """Whether the Automations module is loaded, so the registered automations are working."""
        return self._runner is not None

    def register(self, source: str, callback: AutomationCallback) -> SystemAutomation:
        """Register a system automation. It is removed when the extension is unloaded.

        Examples
        --------
        In the setup function of a plugin ::

            async def goodbye(signal: AutomationSignal) -> None:
                await forget_scores(signal.guild_id, signal.data["user"])


            async def setup(bot: Bot) -> None:
                bot.automations.register(
                    '''
            automation forget_scores:
                description: "Deletes the scores of whoever leaves the server."
                trigger:
                    on member leave:
                        notify(user: member::id)
            ''',
                    goodbye,
                )

        Parameters
        ----------
        source: :class:`str`
            Skrix code of the automation. Its name has to be unique in the extension.
        callback: :class:`Callable`
            Coroutine function called for every ``notify``. It has to be defined in the extension.

        Raises
        ------
        TypeError
            The callback is not a coroutine function.
        ValueError
            The callback is not part of an extension, or the code is not valid. The code is only
            checked while the Automations module is loaded. Otherwise, its errors are logged later.
        """
        if not inspect.iscoroutinefunction(callback):
            raise TypeError("The callback must be a coroutine function.")
        extension = _extension(getattr(callback, "__module__", None))
        automation = SystemAutomation(source, callback, extension)
        if self._runner is not None:
            self._runner.add_system(automation)
        self._automations.append(automation)
        return automation

    def unregister(self, automation: SystemAutomation) -> None:
        """Remove an automation. It does nothing if it was already removed."""
        if automation in self._automations:
            self._automations.remove(automation)
            if self._runner is not None:
                self._runner.remove_system(automation)

    @property
    def registered(self) -> list[SystemAutomation]:
        """The registered automations."""
        return list(self._automations)

    @property
    def events(self) -> dict[str, AutomationEvent]:
        """The registered events, by name."""
        return dict(self._events)

    def register_event(
        self,
        name: str,
        label: str,
        variables: Mapping[str, EventVariable] | None = None,
        *,
        member: bool = True,
    ) -> AutomationEvent:
        """Add an event that the automations can react to. It is removed when the extension is unloaded.

        Use :meth:`dispatch` every time it happens. The extension that calls this method owns it.

        Examples
        --------
        ::

            song_play = bot.automations.register_event(
                "song play",
                "A song starts",
                {"song::title": EventVariable("The title of the song", "Never gonna")},
            )

        Parameters
        ----------
        name: :class:`str`
            Lowercase words, such as ``song play``. It has to be unique in the bot.
        label: :class:`str`
            A short sentence that the dashboard shows, such as ``A song starts``.
        variables: :class:`dict`[:class:`str`, :class:`EventVariable`] | :data:`None`
            What the automations can read, with names such as ``song::title``. The servers can
            write it in any channel, so do not include anything private.
        member: :class:`bool`
            Whether it is about someone, who has to be given to :meth:`dispatch`.

        Raises
        ------
        ValueError
            Something is not valid, or there is already an event with that name.
        """
        extension = _extension(sys._getframe(1).f_globals.get("__name__"))
        variables = dict(variables or {})
        if len(name) > 50 or not _EVENT.fullmatch(name):
            raise ValueError(
                "The name of an event can only have lowercase words, and 50 characters."
            )
        if name in _BUILT_IN or name in self._events:
            raise ValueError(f"There is already an event called {name!r}.")
        if not label or len(label) > 100:
            raise ValueError("The label must have between 1 and 100 characters.")
        for path in variables:
            found = _VARIABLE.fullmatch(path)
            if found is None or found[1] in _RESERVED:
                raise ValueError(f"{path!r} is not valid, use a name like song::title.")
        event = AutomationEvent(name, label, variables, member, extension)
        if self._runner is not None:
            self._runner.add_event(event)
        self._events[name] = event
        return event

    def unregister_event(self, event: AutomationEvent) -> None:
        """Remove an event. It does nothing if it was already removed."""
        if self._events.get(event.name) is event:
            del self._events[event.name]
            if self._runner is not None:
                self._runner.remove_event(event)

    def dispatch(
        self,
        event: AutomationEvent,
        guild_id: int,
        *,
        member: rcrd.Member | rcrd.User | AutomationMember | None = None,
        values: Mapping[str, str | float | bool] | None = None,
    ) -> None:
        """Run the automations of a server that react to an event, in the background.

        It does nothing if the Automations module is not loaded.

        Examples
        --------
        ::

            bot.automations.dispatch(
                song_play, guild_id, member=member, values={"song::title": song.title}
            )

        Parameters
        ----------
        event: :class:`AutomationEvent`
            What :meth:`register_event` returned.
        guild_id: :class:`int`
            ID of the server where it happened.
        member: :class:`rcrd.Member` | :class:`rcrd.User` | :class:`AutomationMember` | :data:`None`
            Who it is about.
        values: :class:`dict`[:class:`str`, :data:`Any`] | :data:`None`
            The value of every variable of the event.

        Raises
        ------
        ValueError
            The member or the values are not the ones that the event declares.
        """
        values = values or {}
        if (member is not None) != event.member:
            raise ValueError(
                f"{event.name!r} {'needs' if event.member else 'does not have'} a member."
            )
        if values.keys() != event.variables.keys():
            raise ValueError(
                f"{event.name!r} needs these values: {', '.join(event.variables)}."
            )
        context: dict[str, Any] = {"message": None, "member": None}
        if member is not None:
            context["member"] = _member_values(member)
        for path, value in values.items():
            if not event.variables[path].accepts(value):
                raise ValueError(f"{path} must have the same type as its example.")
            group, _, name = path.partition("::")
            context.setdefault(group, {})[name] = value
        if self._runner is not None and self._events.get(event.name) is event:
            self._runner.dispatch_event(event, guild_id, context)

    def attach(self, runner: _Runner | None) -> None:
        """Set what runs the automations. Only for the Automations module."""
        self._runner = runner

    def forget(self, contains: Callable[[str], bool]) -> None:
        """Remove the ones of an extension, given a function that says what is part of it."""
        for automation in tuple(self._automations):
            if contains(automation.module):
                self.unregister(automation)
        for event in tuple(self._events.values()):
            if contains(event.module):
                self.unregister_event(event)


def _member_values(
    member: rcrd.Member | rcrd.User | AutomationMember,
) -> dict[str, str | int]:
    if isinstance(member, AutomationMember):
        name = member.name
    else:
        user = member.user if isinstance(member, rcrd.Member) else member
        name = user.username if user is not None else member.display_name
    return {"id": member.id, "name": name, "display_name": member.display_name}

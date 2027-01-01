# Plugins

This folder is meant to store all third-party plugins that can be installed.

All these plugins fall to the specific terms in the ``LICENSE`` which refer to it.

## Structure

All plugins must be a folder that may have any name but must have an ``extension.yml`` (mind the ``yml``)
that defines the properties of each plugin.

The dependencies of a plugin are not installed with PikiBot. Plugins and modules whose dependencies are missing are
skipped with a warning when the bot starts; install the ones listed in their ``extension.yml`` to enable them.

This is the table of the keys it must have:

| Field name | Field type | Description |
| :--------: | :--------: | :---------: |
| name | string | The name of the extension |
| description? | ?string | The description of the extension |
| version | string | A PEP440 version identifier representing the version of this extension |
| entrypoint | entrypoint object | Entrypoint metadata |
| author | author object | Author info |
| license? | ?string | The license the plugin is licensed under |
| dependencies? | dict of dependencies | The dependencies that must be installed to use the plugin |
| migrations? | string | The folder with the database migrations, relative to the plugin's folder. Defaults to ``migrations`` |
| always_enabled? | bool | Whether servers cannot turn the extension off in the dashboard. Defaults to ``false`` |
| locales? | string or locales object | The folder with the translations. See [Translations](#translations) |
| extras | dict | Extra plugin information |

### Entrypoint object

| Field name | Field type | Description |
| :--------: | :--------: | :---------: |
| module | string | The module where the setup and teardown are located |
| setup | string | The function name following the ``async (bot: PikiBot) -> None`` structure that executes the setup |
| teardown | ?string | The function name following the ``async (bot: PikiBot) -> None`` structure that executes the teardown |

### Author object

| Field name | Field type | Description |
| :--------: | :--------: | :---------: |
| name | string | The author name |
| email? | ?string | The author email |
| extras | dict | Extra author metadata |

### Dependency

| Field name | Field type | Description |
| :--------: | :--------: | :---------: |
| name | string | The canonical name of the package the plugin depends on |
| version | string | The versions the dependency is under, follows pip version specifier (``>=3.0``, ``>3,<4``, etc.) |

### Locales object

``locales: locales`` is the same as an object with only the ``path``.

| Field name | Field type | Description |
| :--------: | :--------: | :---------: |
| path? | string | The folder with the translations, relative to the plugin's folder. Defaults to ``locales`` |
| catalog? | string | The catalog used when nothing else is chosen. Defaults to ``messages`` |
| commands? | bool | Whether the commands are translated: their names, descriptions, options and help. Defaults to ``true`` |

## Translations

Every plugin and module has its own translations, in the folder that ``locales`` says:

```yaml
locales: locales
```

```
MyPlugin/
├── extension.yml
└── locales/
    ├── es/LC_MESSAGES/messages.po
    └── pt-BR/LC_MESSAGES/messages.po
```

They are [gettext](https://docs.python.org/3/library/gettext.html) catalogs, whose keys are the texts of the code. There is
no need to compile them. ``reload_extension`` reads them again.

```po
msgid "play"
msgstr "reproducir"

msgid "The queue is empty"
msgstr "La cola está vacía"
```

The names of the folders are the ones of the languages of Discord, or only their first part: ``es`` is used for both ``es-ES``
and ``es-419``. What is not translated is shown as it is in the code.

**Commands** are translated without doing anything else. Sync them after changing their translations. Names have to follow the
rules of Discord, and the ones that do not are ignored with a warning. To keep the commands as they are, and only translate the
answers:

```yaml
locales:
  path: locales
  commands: false
```

A single command, group or bundle can do something else with ``localize=True`` or ``localize=False``.

The **name and the description** of ``extension.yml`` are translated too, in the help command and when the plugin is turned off.

**Everything else** is translated when it is sent, in the language of the server:

```python
await ctx.respond(await ctx.translate("The queue is empty"))

# Without a context, such as in a loop or a button
text = await bot.translate("The giveaway ended", __name__, guild_id=guild_id)
```

Both accept strings, embeds, components and lists of components. Translate texts with values before adding them, as in
``(await ctx.translate("Playing {song}")).format(song=song)``.

When there are many texts, or they are in functions that do not have the context, such as the ones that raise errors, use
``Texts``. It does not have to be awaited, and it knows the language of the command, button or form that is being answered:

```python
from PikiBot.API import N_, Texts

tr = Texts(__name__)
TITLES = {"queue": N_("Queue")}  # N_ marks a text that is translated later, with tr(TITLES["queue"])

raise PlayerError(tr("{song} is already playing", song=song))
```

In a loop, set the language first: ``with bot.use_locale(await bot.languages.resolve(guild_id)):``. Tasks
start with the language of the command that created them, so the ones that last longer also need it. With ``None``, texts are
not translated. Do not name it ``_`` in
functions that also use ``_`` for the values they ignore, as in ``_, account = ...``.

**The errors of rcrd**, such as the one of a missing option, are always in English, and so are the logs. ``explain_error``
translates them when they are shown:

```python
@rcrd.error_handler
async def on_command_error(self, ctx, error):
    if not isinstance(error, UsageError):
        raise error
    await ctx.respond(explain_error(error, ctx), ephemeral=True)
```

**The catalogs** do not have to be written by hand. This adds the texts of the commands and the ones inside ``tr``, ``_``,
``N_`` and ``translate``, removes the ones that no longer exist, and keeps what is already translated. ``LOCALES`` is only
needed to add languages:

```sh
make i18n-extract EXTENSION=PikiBot/Plugins/MyPlugin LOCALES=es,fr
```

Discord allows 8000 characters in each command with its subcommands, options and choices, counting the longest translation of
each text. Split the biggest groups before translating them.

**The help command** and the other texts of the bot itself are in ``PikiBot/Core/locales``, and are updated with
``EXTENSION=PikiBot/Core``. To change any of them without touching the bot, translate it in the ``locales_path`` of
``PikiBot``, which goes first. The texts given to a help command, such as its ``no_category``, are translated there too.

**Catalogs** split the translations of a language in several files. Each text uses the ``catalog`` of ``extension.yml``, unless
it has one of its own:

```python
@group("radio", "Listen to the radio", localization_domain="radio")  # its commands use it too
async def radio(ctx: Context) -> None:
    await ctx.respond(await ctx.translate("Nothing is playing", domain="radio"))
```

### The language of a server

Each server can choose its language in the dashboard. If it does not, it is the one it has in Discord, and otherwise the
``default_locale`` of the bot, which is English. ``ctx.locale`` has it in a command, and ``await bot.languages.resolve(guild_id)``
anywhere else. The names of the slash commands are different: Discord shows them in the language of each person.

## Database migrations

A plugin with database models, which must be in files named ``models.py``, can include its migrations. They are
in the ``migrations`` folder by default. If the plugin uses that name for something else, set another one in its
``extension.yml``, even if it has no database migrations:

```yaml
migrations: db-migrations
```

Generate them with
``uv run db-revision --plugins <folder> "what changed"`` and distribute them with the plugin, so that
``uv run db-upgrade`` applies them.

The tables of a plugin can refer to the ones of the modules, as modules are migrated first. Plugins are migrated in
alphabetical order of their folders.

## Data that changes in the dashboard

The bot and the dashboard only share the database, so the bot has to know when something changes there. In a migration,
``notify_changes`` adds the triggers that announce the changes of a table:

```python
from PikiBot.API import notify_changes, stop_notifying_changes


def upgrade() -> None:
    op.create_table("my_plugin_settings", ...)
    notify_changes("my_plugin_settings", "my_plugin")


def downgrade() -> None:
    stop_notifying_changes("my_plugin_settings", "my_plugin")
    op.drop_table("my_plugin_settings")
```

The second argument is the topic, which should start with the name of the plugin. Set ``guild_column`` if the ID of the
server is not in ``guild_id``, and ``columns`` if only the updates of some of them matter. Only the topic and the ID of
the server are sent, never data. A table without the ID of the server needs a trigger of its own.

``GuildCache`` keeps something of each server in memory, and reads it again after its topic is announced:

```python
from PikiBot.API import GuildCache

settings = GuildCache("my_plugin", store.load_settings)  # async (guild_id) -> Settings

await settings.get(guild_id)  # only reads the database the first time and after a change
settings.invalidate(guild_id)  # optional, after saving, to not wait for the event
await settings.close()  # in the teardown
```

- Use it for small things that are needed often, such as the settings that every message checks. Read the rest from the
  database when someone asks for it, so that it does not use memory.
- It keeps 256 servers for up to 10 minutes. Change it with ``maxsize`` and ``ttl``.
- Everyone gets the same object, so do not change it. Errors are raised by ``get``, and are not kept.
- To do something when the data changes, use ``Database.events.subscribe(topic, callback)`` instead.

## System automations

A plugin can register automations of its own, called system automations, in ``bot.automations``. They are written in
Skrix like the ones of the servers, and react to the same events, but **they cannot do anything in Discord**: ``send``
and ``message`` are not valid in them. All they can do is call ``notify``, which runs a function of the plugin.

```python
from PikiBot.API import AutomationSignal, Bot

FORGET_SCORES = """
automation forget_scores:
    description: "Deletes the scores of whoever leaves the server."
    trigger:
        on member leave:
            notify(user: member::id)
"""


async def forget_scores(signal: AutomationSignal) -> None:
    await delete_scores(signal.guild_id, signal.data["user"])


async def setup(bot: Bot) -> None:
    bot.automations.register(FORGET_SCORES, forget_scores)
```

- They work in every server. The dashboard shows them in each one, with their blocks and their code, and whoever manages
  the server can disable them there, but not edit them. Write a ``description`` that explains what is lost by disabling
  it, and do not use them for something the plugin needs to work.
- ``notify`` takes named arguments, which are received in ``signal.data``, and can be called up to 3 times for each
  event. ``signal.values`` has everything the automation could read.
- The events are ``message create``, ``message update``, ``member join``, ``member leave`` and the ones that the extensions
  add (see below). The ones of bots and of the channels that the server ignores are not received.
- The function has to be defined in the plugin. Its errors are logged, and do not affect the other automations.
- They are removed when the plugin is unloaded, so ``teardown`` does not have to do it. Use
  ``bot.automations.unregister`` to remove one before.

They are run by the Automations module. ``bot.automations`` always exists, and ``bot.automations.loaded`` says whether
that module is loaded. They can be registered without it, and will work if it is loaded later. If the plugin has to work
without the module, check it when the event happens:

```python
@rcrd.listen("GUILD_MEMBER_REMOVE")
async def on_member_remove(self, event: rcrd.GuildUser) -> None:
    if not self.bot.automations.loaded:
        await delete_scores(event.guild_id, event.user.id)
```

The limit is on the automation, and not on the function: that one is normal code of the plugin, which can do the same as
the rest of it.

## Events for the automations

Any plugin can also add its own events. The automations that people make in their servers can react to them, and those
can send messages, so this is how to let each server choose what happens. They appear in the editor of the dashboard next
to the other events, with their variables.

```python
from PikiBot.API import AutomationEvent, Bot, EventVariable

song_play: AutomationEvent


async def setup(bot: Bot) -> None:
    global song_play
    song_play = bot.automations.register_event(
        "song play",
        "A song starts",
        {
            "song::title": EventVariable("The title of the song", "Bohemian Rhapsody"),
            "song::minutes": EventVariable("How many minutes it lasts", 6),
        },
    )


def started(bot: Bot, member: rcrd.Member, song: Song) -> None:
    bot.automations.dispatch(
        song_play,
        member.guild_id,
        member=member,
        values={"song::title": song.title, "song::minutes": song.minutes},
    )
```

A server can then write this, or do the same with blocks:

```
automation now_playing:
    trigger:
        on song play:
            if song::minutes < 10:
                send "{member::display_name} is playing {song::title}" to "123456789012345678"
```

- The name has lowercase words, and is unique in the whole bot, so start it with what the plugin is about. The label is a
  short sentence for the dashboard, and the example of each variable is used in its preview.
- ``dispatch`` needs every variable, with the same type as its example, and a member. Use ``AutomationMember`` if there is
  not one of rcrd, or register the event with ``member=False`` if it is not about anyone.
- It does not wait for the automations, and does nothing if the Automations module is not loaded.
- **The servers can write the variables in any channel**, so do not include anything private.
- The event is removed when the plugin is unloaded. The automations that use it stop working until it is back.

## Servers that turn the plugin off

Every server can turn off modules and plugins in the dashboard. The commands, listeners, buttons and forms of the plugin are
not run there, and you do not have to do anything for it. Check it yourself only for what the plugin does on its own:

```py
if await bot.switches.is_enabled(guild_id, __name__):  # cached
    ...

off = await bot.switches.disabled_guilds(__name__)  # for loops that work in every server
```

`Database.events.subscribe("modules", callback)` tells when a server changes it. If a listener has to receive the events
of every server anyway, add `@ignores_switch` below `@rcrd.listen(...)`. Everything is on without the Dashboard module.

## Documentation of the commands

The commands of the plugin have their own page in `/docs` of the dashboard, which is public. It shows their descriptions,
options, permissions and docstrings, so write them for the people who use the bot. Use `hidden=True` for the commands that
should not be there or in `/help`.

In your texts, get the prefix with `await bot.prefixes.shown(guild_id)`, because each server can have its own.

## What's the difference between ``Modules`` and ``Plugins``?

``Modules`` are included by default with PikiBot and are made by the maintainers, while ``Plugins`` are third-party installable
extensions made by external authors.

More information on this may be found in the ``LICENSE``.

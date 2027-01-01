# PikiBot

**PikiBot** is a modular Discord bot built in Python using ``rcrd``.

> ❗ **Project in development**
> PikiBot is still in a development phase. Structure, API, and other parts of the project may change
> before releasing a stable version.

## Project Structure

```
PikiBot/
├── Core/     # Main bot implementations
├── Modules/  # Official modules
├── API/      # Public API for developers
└── Plugins/  # Third-party plugins and extensions
```

### Core

Contains the main implementation of PikiBot and all its components required for it to work.

### Modules

Official modules that provide additional functionalities to the bot.

### API

Public interface for plugins and extensions developers.

API is built to provide an easy-to-use communication with PikiBot without having to modify the
source code directly.

### Plugins

Plugins let you add extra independent functionalities to PikiBot.

Plugins may be developed and distributed by third parties and may use their own terms and licenses,
as log as they keep the original license to PikiBot and do not show more governance over the source
code than the ones expressly specified in [PikiBot's License](./LICENSE.md).

Modules and plugins can register their own automations, which tell them what happens in the servers and cannot send
messages. See the [guide for plugins](./PikiBot/Plugins/README.md#system-automations).

## Installation

> **PyPI installation for developers not yet available**

To run the bot from its source code, copy `.env.example` to `.env`, fill it in and use the example entrypoint,
[`main.py`](main.py):

```sh
uv sync --group default-modules-deps  # with the dependencies of the default modules
uv run db-upgrade
uv run python main.py
```

## Logs

`bot.run()` and `bot.start()` show the logs in the terminal with colors. Pass `log_level=logging.DEBUG` to see more, or
`log_level=None` to configure logging yourself. If logging was already configured, it is not changed.

Colors are not used when the output is not a terminal, such as a file. Set the `NO_COLOR` environment variable to disable
them, or `FORCE_COLOR` to always use them, for example in Docker.

## Commands

Every module has its commands in one group, such as `/giveaway`, `/music`, `/pikit` or `/ticket`. The economy has three, `/eco`,
`/company` and `/gov`, because Discord only allows 8000 characters in each one, counting the longest translation. After installing the bot, and when they
change, register them on Discord with the `tinker sync` command.

`/help` shows a collapsible for every module and plugin with the commands inside, and `/help company job` explains a group or
a command. It is a `PikiCollapsibleHelpCommand`, which can be configured, or replaced by any other `PikiHelpCommand`:

```py
bot = PikiBot(help_command=PikiCollapsibleHelpCommand(color=0x5865F2, slash=False), ...)
```

### Prefix

`PikiBot(prefix="!")` is the default prefix. Each server can choose its own in the dashboard, and it is the one that the text
commands use there, and that `/help` shows. `await bot.prefixes.shown(guild_id)` returns the one of a server. They are kept in
memory until the `settings` event says that a server changed its own, so messages do not query the database.

### Languages

Each module and plugin has its own translations, in the folder set by the `locales` key of its `extension.yml`. See the
[guide for plugins](./PikiBot/Plugins/README.md#translations).

`PikiBot(default_locale="en", ...)` is the default language. Each server can choose one in the dashboard, and the ones that do
not use the language that they have in Discord. `await bot.languages.resolve(guild_id)` returns the one of a server. The
dashboard only offers the languages that something is translated to.

`locales_path` is a folder for the commands that are not part of any extension, and for the extensions without `locales`. Pass
`use_i18n=False` to not translate anything.

### Documentation

With `dashboard_url`, `/help` has buttons that open the dashboard and the documentation of what it is showing. `main.py` reads
it from `DASHBOARD_URL`. The Dashboard module sends the commands of the modules and plugins to the website, which shows them in
`/docs`. Hidden commands and the ones of specific servers are not sent.

### Groups

A big group can be written in several bundles. `PikiGroup.include` moves the commands of the others into it:

```py
country, market = Country(), Market()
country.eco.include(market)  # /eco market offers
for bundle in (country, market):
    bot.add(bundle)
```

Discord allows 25 commands and groups inside of each group, and two levels of them.

## Database migrations

The connection is read from `DATABASE_URI` in the `.env` file. If it contains `{password}`, it is replaced
with `DATABASE_PW`.

Each module and plugin has its own migrations and its own version table in the database. This way they can be migrated
separately, and removing a plugin does not affect the rest. The migrations are in the folder set by the `migrations` key
of its `extension.yml`, which is `migrations` by default.

| Command | Description |
| :-----: | :---------: |
| `uv run db-upgrade` | Applies the pending migrations |
| `uv run db-revision "what changed"` | Generates a migration for each module and plugin whose `models.py` files differ from the database. Review them before applying them |

Both include every installed module and plugin by default, modules first. Use `--modules` and `--plugins` with the
names of their folders, separated by commas, to include only those:

```sh
uv run db-upgrade --modules Economy,Automations
uv run db-upgrade --modules Economy --plugins MyPlugin
uv run db-revision --plugins MyPlugin "add the scores table"
```

If only one of the options is used, nothing of the other kind is included.

Any other [Alembic](https://alembic.sqlalchemy.org) command is available through `uv run db-alembic`, which always needs
at least one of the options:

```sh
uv run db-alembic --modules Economy history
uv run db-alembic --plugins MyPlugin downgrade -1
```

## Database events

The bot is told when the data changes, even if something else changed it, such as the dashboard. The migrations add
triggers that send the topic and the ID of the server through `NOTIFY pikibot_events`, and extensions can subscribe to
do something about it:

```py
def on_change(event: DatabaseEvent) -> None:
    # The ID is None after reconnecting, as changes may have been missed.
    ...

unsubscribe = Database.events.subscribe("giveaways", on_change)
```

To only keep in memory something of each server, use `GuildCache`, which clears it when it changes. `notify_changes` adds the
triggers in a migration. See the [guide for plugins](./PikiBot/Plugins/README.md#data-that-changes-in-the-dashboard).

Never send data in a notification, because every role of the database can listen to them.

This uses its own connection, which cannot go through a connection pooler. If `DATABASE_URI` does, set the non-pooled one
in `DATABASE_DIRECT_URI` and pass it to the bot as `db_events_url`. It can also contain `{password}`. Pass
`use_db_events=False` to not listen.

## Turning modules off

Each server can turn off modules and plugins in the dashboard, which are all on by default. The bot checks it before running
any command, listener, button or form (`bot.switches`). What a server turned off is read from the database the first time
something happens in it, and then kept in memory until the `modules` event says that it changed. Dashboard and Tinker cannot
be turned off. See the [guide for plugins](./PikiBot/Plugins/README.md#servers-that-turn-the-plugin-off).

## Versioning

This project tries to follow [Semantic Versioning](https://semver.org/).

- MAJOR version releases are done only when a breaking change is done.
- MINOR version releases are done when adding new functionalities with backward compatibilities with other ``MINOR`` versions under the same ``MAJOR``.
- PATCH version releases are done only for emergency or important bug fixes.

## License

Original Software of PikiBot is licensed under **PikiBot Noncommercial License 1.1.0**.

This license allows using, modifying, and distributing the Original Software for noncommercial purposes,
subject to the license's terms and conditions.

PikiBot's public API is governed by an independent license.

Plugins and independent contributions may be licensed under other licenses.

Check [`LICENSE.md`](./LICENSE.md) for more information regarding the terms of the license and Original Software.

## Project Status

PikiBot is being constantly developed.

The API, plugins system, and main internal structure may suffer breaking changes.

At the moment, the project may be considered as experimental and does not provide any API stability warranty.

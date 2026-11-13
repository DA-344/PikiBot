# Economy — Official PikiBot Module

An economic, political, and cross-server simulation for PikiBot (version **0.3.0, experimental**).
Each Discord server is a **country** with its own currency, treasury, policies, companies, and market, and can
trade with other servers. The module implements the “PikiBot Economy” specification (see `docs/ROADMAP.md`
for the status of each section).

> This module was written without being run against Discord, SQLAlchemy, or msgspec. The decree and metrics
> unit tests pass; the `msgspec` schemas and policy engine, SQL, international trade, and commands have only
> been reviewed statically. Run `tests/test_ledger_integration.py` (with `ECONOMY_TEST_DSN` pointing to your
> PostgreSQL database, or with `aiosqlite` for SQLite) before using it in production.

## Installation

The module lives in `PikiBot/Modules/Economy` and is loaded by `PikiBot.load_default_modules()` (`extension.yml`
declares `entrypoint: main.setup`). It uses the **PikiBot database** (`use_db=True` and `engine`) and defines
its models with `@database_model(table_name=...)` from `PikiBot.API`, so the `eco_*` tables are created when
`create_db_tables=True`.

It is designed for **PostgreSQL with asyncpg** (`postgresql+asyncpg://…`): `NUMERIC` for rates, `JSONB`,
`timestamptz`, `BIGSERIAL`, SAVEPOINTs for inserts that may conflict with a unique constraint, and ordered
account locking. There are no migrations (`create_all` only creates new tables). If you change models in a
populated database, migrate it manually with Alembic or SQL.

**Database-backed data with foreign keys:** the catalog (sectors, goods and categories, recipes, projects,
milestones) and decree definitions live in tables (`eco_sector`, `eco_good`, `eco_recipe`, …). They are seeded
the first time the module runs (idempotently, in `core/catalog.py`) and can be edited or extended in the database
without changing the code. Accounts, inventories, and offers reference their citizen or company by foreign key;
the representative is also linked to a citizen by foreign key. Work cooldowns are stored in `eco_work_cooldown`
with foreign keys to both the country (server) and citizen, so they survive bot restarts.

**Compact value objects and JSON with `msgspec`:** immutable domain results, catalog entries, ledger values,
settings, and policy evaluation values use slotted `msgspec.Struct` types to reduce per-object overhead. JSON data
(policies, decrees, statistics, audit records, referendums) is also defined with `msgspec.Struct` in
`core/schemas.py`. The `MsgspecJSON` column validates data and reconstructs typed objects when reading and writing.
SQLAlchemy table models remain SQLAlchemy models. Closed internal vocabularies (decree, account, company, government, policy, trade, proposal, fraud, status, and ledger entry kinds) use shared string enums in `core/enums.py`; their existing string values remain unchanged at database and JSON boundaries.

**No changes to the bot object:** `setup` creates a dedicated service and passes it to each cog through its
constructor; it does not add attributes such as `bot.economy`. Platform-wide settings are configured in
`SETTINGS` (`main.py`), while each country sets its own rules through decrees.

Prefix commands require the `message_content` intent (and `members` to suspend citizens who leave the server).
Hybrid commands are also available as slash commands.

## Getting started in a server

1. An administrator with *Manage Server* permission runs `eco found Piki PKB $ 2 24` (name, currency code,
   symbol, decimal places, and **hours per economic cycle/day**) and `eco mint 50000`.
2. Each user runs `eco join`. The administrator appoints a representative with `gov representative @user`.
3. The representative sets **decrees** (`gov decrees`, `gov decree labor.max_hours_per_cycle 6`) and policies
   (`gov policies wizard`, `gov policies template vat`, …).
4. Hiring and production: `company create Farm agriculture`, `company job post 1 Laborer 5`,
   `company job take 1`, `company job work`, `company produce 1 grow_wheat`, `market sell wheat 5 2.5 1`.
5. Trade: use `trade offers` and `trade buy`. The treasury must provide liquidity with `trade deposit` to pay
   for exports.

## Commands (hybrid: prefix and `/`)

Use `eco guide` for an interactive handbook covering citizenship, work, company setup, production, sales, and payroll.
Slash command fields suggest available sectors, goods, recipes, projects, decree keys, government and company types,
policy templates and scopes, ranking metrics, and company names with their IDs. Sector suggestions are limited to
unlocked sectors, except for the sector unlock command, which suggests sectors whose prerequisites are met. Economy
responses use Components V2 cards with a shortcut to the guide; the guide itself has chapter selection and navigation.

| Group | Commands |
| --- | --- |
| `eco` | `info`, `found`, `join`, `guide`, `balance`, `history`, `pay`, `mint`, `audit`, `stats`, `ranking`, `diagnostics`, `flags` |
| `gov` | `status`, `representative`, `type`, `decrees list/set/reset/logs`, `elections start/status/candidate/vote`, `proposals list/decree/policy/vote`, `sectors list/unlock/projects/license/fund`, `projects list/start`, `policies list/scopes/wizard/template/add/edit/toggle/rollback/simulate` |
| `company` | `mine`, `all`, `create`, `deposit`, `withdraw`, `dividend`, `shares list/transfer`, `coop add`, `info`, `recipes`, `produce`, `job post/list/take/work/quit` |
| `market` | `offers`, `goods`, `prices`, `stock`, `sell`, `buy`, `cancel` |
| `trade` | `offers`, `buy`, `rate show/set`, `deposit`, `embargo` |
| `bank` | `status`, `quote`, `loan`, `loans`, `repay`, `restructure`, `capitalize` |

## Structure

```
Economy/
├── extension.yml        # Metadata and entry point (see PikiBot/Plugins/README.md for the format)
├── main.py              # Setup and teardown
├── core/                # Money, models (@database_model), decrees, policy engine, cycles
├── domain/              # Services: countries, companies, market, trade, banking, government, …
├── cogs/                # Discord interface (parsing, permissions, and presentation)
├── docs/                # ARCHITECTURE.md, POLICIES.md, DECREES.md, ROADMAP.md
└── tests/               # Unit tests (engine, money) and integration tests (ledger)
```

See `docs/ARCHITECTURE.md` for the architecture, `docs/POLICIES.md` for policies, and `docs/DECREES.md` for
decrees such as working hours and shifts per day.

## License

This module is part of PikiBot’s *Original Software* (`Modules/`): **PikiBot Noncommercial License 1.1.0**
(see the root `LICENSE.md`). Third-party plugins that use it must rely on the public API.

## Tests

```
python -m unittest PikiBot.Modules.Economy.tests.test_policy_engine PikiBot.Modules.Economy.tests.test_rules_metrics   # no external dependencies
python -m unittest PikiBot.Modules.Economy.tests.test_ledger_integration # requires sqlalchemy + asyncpg/aiosqlite + PikiBot environment
```

Contribution note: the project’s AI contribution policy (`.github/AI_CONTRIBUTION_POLICY.md`) requires
contributors to understand and explain the code they submit. Review it before opening a pull request.

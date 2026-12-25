"""Example entrypoint. Copy ``.env.example`` to ``.env``, fill it in and run this file."""

import asyncio
import os
from urllib.parse import quote

import dotenv
import rcrd
from sqlalchemy.ext.asyncio import create_async_engine

from PikiBot.API import PikiBot


def database_url(name: str) -> str | None:
    """Get a URL from the environment. It can contain ``{password}``."""
    password = quote(os.environ.get("DATABASE_PW", ""), safe="")
    return os.environ.get(name, "").replace("{password}", password) or None


async def main() -> None:
    """Start the bot."""
    dotenv.load_dotenv()

    url = database_url("DATABASE_URI")
    if url is None or not os.environ.get("DISCORD_TOKEN"):
        raise SystemExit("Set DISCORD_TOKEN and DATABASE_URI in .env")

    bot = PikiBot(
        prefix="!",
        intents=(
            rcrd.default_intents()
            | rcrd.Intents.MESSAGE_CONTENT
            | rcrd.Intents.GUILD_MEMBERS
        ),
        use_db=True,
        engine=create_async_engine(
            url,
            # Needed when the database is behind a connection pooler.
            connect_args={"prepared_statement_cache_size": 0},
            # The database closes the connections that are not being used, so they are checked first.
            pool_pre_ping=True,
            pool_recycle=300,
        ),
        db_events_url=database_url("DATABASE_DIRECT_URI"),
        dashboard_url=os.environ.get("DASHBOARD_URL"),
    )

    await bot.start(os.environ["DISCORD_TOKEN"])


if __name__ == "__main__":
    asyncio.run(main())

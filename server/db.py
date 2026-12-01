from importlib.resources import files
from typing import Any

import asyncpg

MIGRATION_LOCK_ID = 731_200_001


class Params:
    def __init__(self, *initial: Any) -> None:
        self.values: list[Any] = list(initial)

    def add(self, value: Any) -> str:
        self.values.append(value)
        return f"${len(self.values)}"


async def create_pool(database_url: str) -> asyncpg.Pool:
    return await asyncpg.create_pool(database_url, min_size=1, max_size=10)


def _migration_files() -> list[tuple[str, str]]:
    directory = files("server") / "migrations"
    return sorted((entry.name, entry.read_text()) for entry in directory.iterdir() if entry.name.endswith(".sql"))


async def migrate(pool: asyncpg.Pool) -> list[str]:
    applied_now: list[str] = []
    async with pool.acquire() as conn:
        await conn.execute("SELECT pg_advisory_lock($1)", MIGRATION_LOCK_ID)
        try:
            await conn.execute(
                "CREATE TABLE IF NOT EXISTS schema_migrations ("
                "name text PRIMARY KEY, applied_at timestamptz NOT NULL DEFAULT now())"
            )
            already_applied = {row["name"] for row in await conn.fetch("SELECT name FROM schema_migrations")}
            for name, sql in _migration_files():
                if name in already_applied:
                    continue
                async with conn.transaction():
                    await conn.execute(sql)
                    await conn.execute("INSERT INTO schema_migrations (name) VALUES ($1)", name)
                applied_now.append(name)
        finally:
            await conn.execute("SELECT pg_advisory_unlock($1)", MIGRATION_LOCK_ID)
    return applied_now

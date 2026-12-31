"""Database access: one small connection pool and a few helpers."""
import json
from pathlib import Path

import asyncpg

from .config import settings

pool: asyncpg.Pool | None = None


async def _setup(con: asyncpg.Connection) -> None:
    await con.set_type_codec(
        "jsonb", encoder=json.dumps, decoder=json.loads, schema="pg_catalog"
    )


async def connect() -> None:
    global pool
    local = settings.is_local or "localhost" in settings.database_url
    pool = await asyncpg.create_pool(
        settings.database_url,
        min_size=1,
        max_size=8,
        init=_setup,
        statement_cache_size=0,  # needed when Supabase's connection pooler is used
        ssl=None if local else "require",
        command_timeout=20,
    )
    await pool.execute((Path(__file__).parent / "schema.sql").read_text(encoding="utf-8"))


async def close() -> None:
    if pool:
        await pool.close()


async def count(kind: str, label: str = "", n: int = 1) -> None:
    """Add to a daily counter (days follow Indian time)."""
    await pool.execute(
        """insert into daily_totals (day, kind, label, n)
           values ((now() at time zone 'Asia/Kolkata')::date, $1, $2, $3)
           on conflict (day, kind, label) do update set n = daily_totals.n + excluded.n""",
        kind, label[:80], n,
    )

"""Independent audit: SELECT only, no imports from the running bot."""
import asyncio
import hashlib
import json
from datetime import datetime, timezone
from pathlib import Path

import asyncpg
from dotenv import dotenv_values
from sqlalchemy.engine import make_url

ROOT = Path(__file__).resolve().parents[2]
OUT = Path(__file__).resolve().parent


def save(name, value):
    (OUT / name).write_text(json.dumps(value, ensure_ascii=False, indent=2, default=str), encoding="utf-8")


async def main():
    import os
    url = make_url(os.environ.get("DATABASE_URL") or dotenv_values(ROOT / ".env").get("DATABASE_URL"))
    conn = None
    try:
        conn = await asyncpg.connect(host=url.host, port=url.port or 5432, user=url.username,
                                     password=url.password, database=url.database, timeout=12,
                                     server_settings={"default_transaction_read_only": "on",
                                                      "application_name": "false_breakout_independent_readonly_audit",
                                                      "statement_timeout": "20000"})
        async with conn.transaction(isolation="repeatable_read", readonly=True):
            info = dict(await conn.fetchrow("SELECT current_timestamp AS snapshot_at, current_setting('transaction_read_only') AS read_only, version() AS version"))
            schema = [dict(r) for r in await conn.fetch("SELECT table_schema, table_name, column_name, data_type, is_nullable FROM information_schema.columns WHERE table_schema NOT IN ('pg_catalog','information_schema') ORDER BY table_schema,table_name,ordinal_position")]
            save("db_schema.json", schema)
            tables = {(r['table_schema'], r['table_name']) for r in schema}
            counts = {}
            for sch, table in sorted(tables):
                # Identifiers originate solely from information_schema, quoted defensively.
                ident = '"' + sch.replace('"', '""') + '"."' + table.replace('"', '""') + '"'
                counts[f"{sch}.{table}"] = await conn.fetchval(f"SELECT count(*) FROM {ident}")
            for table in ("virtual_trades", "pair_strategy_configs", "trading_pairs", "strategy_change_events", "market_prices"):
                if ("public", table) in tables:
                    rows = [dict(r) for r in await conn.fetch(f'SELECT * FROM public."{table}"')]
                    save(table + ".json", rows)
            info["table_counts"] = counts
            info["source_hashes"] = {str(p.relative_to(ROOT)): hashlib.sha256(p.read_bytes()).hexdigest() for folder in ("script", "database") for p in (ROOT / folder).glob("*.py")}
            save("snapshot_manifest.json", info)
            print(json.dumps(info, default=str, ensure_ascii=False, indent=2))
    except Exception as exc:
        # Never print exception text, connection strings or credentials.
        failure = {"attempted_at": datetime.now(timezone.utc).isoformat(), "error_type": type(exc).__name__, "connected": conn is not None}
        save("db_connection_failure.json", failure)
        print(json.dumps(failure))
    finally:
        if conn is not None:
            await conn.close()


if __name__ == "__main__":
    asyncio.run(main())

"""Read just the requested trades; never import or start the bot."""
import asyncio
from datetime import datetime, timezone
import json
import os
from pathlib import Path

import asyncpg
from dotenv import dotenv_values
from sqlalchemy.engine import make_url

OUT = Path(__file__).resolve().parent
ROOT = OUT.parents[1]


async def main():
    url = make_url(os.environ.get("DATABASE_URL") or dotenv_values(ROOT / ".env")["DATABASE_URL"])
    connection = None
    result = {"checked_at_utc": datetime.now(timezone.utc).isoformat()}
    try:
        connection = await asyncpg.connect(
            host=url.host, port=url.port or 5432, user=url.username,
            password=url.password, database=url.database, timeout=10,
            server_settings={"default_transaction_read_only": "on",
                             "statement_timeout": "10000",
                             "application_name": "manual_readonly_trade_level_check"},
        )
        async with connection.transaction(readonly=True, isolation="repeatable_read"):
            result["transaction_read_only"] = await connection.fetchval("SHOW transaction_read_only")
            columns = await connection.fetch(
                "SELECT column_name FROM information_schema.columns "
                "WHERE table_schema='public' AND table_name='virtual_trades'"
            )
            result["has_strategy_metadata_column"] = any(r["column_name"] == "strategy_metadata" for r in columns)
            if result["has_strategy_metadata_column"]:
                sql = (OUT / "read_trade_levels.sql").read_text(encoding="utf-8")
                sql = sql[sql.index("SELECT"):sql.index("ROLLBACK;")].strip().rstrip(";")
                result["rows"] = [dict(row) for row in await connection.fetch(sql)]
            else:
                result["rows"] = [dict(row) for row in await connection.fetch(
                    "SELECT id,symbol,side,status,wall_price,opened_at "
                    "FROM public.virtual_trades WHERE id IN (14904,1364,3789) ORDER BY id"
                )]
    except Exception as exc:
        result["error_type"] = type(exc).__name__
        result["connected"] = connection is not None
        # Do not log exception messages or connection credentials.
    finally:
        if connection is not None:
            await connection.close()
    (OUT / "readonly_check_result.json").write_text(json.dumps(result, ensure_ascii=False, indent=2, default=str), encoding="utf-8")
    print(json.dumps(result, ensure_ascii=False, indent=2, default=str))


if __name__ == "__main__":
    asyncio.run(main())

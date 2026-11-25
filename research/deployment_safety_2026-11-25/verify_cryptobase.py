"""Compare frozen database rows with a backup's exact snapshot manifest (SELECT only)."""
import argparse
import asyncio
import json
from pathlib import Path

from backup_cryptobase import OUT, connect, row_manifest, targets, write_json


async def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--source", required=True, choices=("env", "pgadmin-vps", "pgadmin-tunnel"))
    parser.add_argument("--baseline", required=True, type=Path)
    args = parser.parse_args()
    baseline = json.loads(args.baseline.read_text(encoding="utf-8"))
    if baseline.get("status") != "verified_archive_not_restore_tested":
        raise ValueError("Baseline is not a verified backup manifest")
    target = targets()[args.source]
    conn = await connect(target)
    try:
        async with conn.transaction(readonly=True, isolation="repeatable_read"):
            current = await row_manifest(conn)
            schema = [dict(row) for row in await conn.fetch(
                "SELECT column_name,data_type,is_nullable,column_default FROM information_schema.columns "
                "WHERE table_schema='public' AND table_name='virtual_trades' ORDER BY ordinal_position"
            )]
        names = sorted(set(current) | set(baseline["tables"]))
        differences = {name: {"baseline": baseline["tables"].get(name), "current": current.get(name)}
                       for name in names if baseline["tables"].get(name) != current.get(name)}
        result = {"all_old_data_equal": not differences, "differences": differences,
                  "tables": current, "virtual_trade_columns": schema,
                  "warning": "Exact equality requires all writers to be stopped; no services were stopped by this script."}
        write_json(OUT / "row_comparison.json", result)
        print(json.dumps(result, ensure_ascii=False, indent=2))
        return 1 if differences else 0
    finally:
        await conn.close(timeout=3)


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))

"""SELECT-only consistent snapshot for historical-level manual audit."""
import asyncio
from datetime import datetime,timezone
import hashlib,json
from pathlib import Path
import sys

ROOT=Path(__file__).resolve().parents[2]
OUT=Path(__file__).resolve().parent
sys.path.insert(0,str(ROOT/'research/deployment_safety_2026-11-25'))
from backup_cryptobase import connect,targets,write_json


async def main():
    conn=await connect(targets()['pgadmin-tunnel'])
    try:
        async with conn.transaction(readonly=True,isolation='repeatable_read'):
            data={'identity':dict(await conn.fetchrow("SELECT current_database() AS database,current_timestamp AS snapshot_at,current_setting('transaction_read_only') AS read_only,current_setting('server_version') AS server_version"))}
            for table in ('virtual_trades','trading_pairs','pair_strategy_configs','runtime_state','strategy_change_events','market_prices'):
                data[table]=[dict(r) for r in await conn.fetch('SELECT * FROM public."'+table+'"')]
            data['schema']=[dict(r) for r in await conn.fetch("SELECT table_name,column_name,data_type,is_nullable FROM information_schema.columns WHERE table_schema='public' ORDER BY table_name,ordinal_position")]
        path=OUT/('database_snapshot_'+datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S%fZ')+'.json')
        write_json(path,data)
        print(path)
        rows=data['virtual_trades']
        from collections import Counter
        print({'trades':len(rows),'statuses':dict(Counter(r['status'] for r in rows)),
               'first_created_at':str(min((r['created_at'] for r in rows),default=None)),
               'last_created_at':str(max((r['created_at'] for r in rows),default=None)),
               'physical_level_null':sum(r.get('historical_level_price') is None for r in rows)})
    finally:
        await conn.close(timeout=3)


if __name__=='__main__':
    asyncio.run(main())

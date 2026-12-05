"""Research snapshot: SELECT-only; never imports bot startup/models."""
import asyncio,hashlib,json,sys
from datetime import datetime,timezone
from pathlib import Path
ROOT=Path(__file__).resolve().parents[2];OUT=Path(__file__).resolve().parent
sys.path.insert(0,str(ROOT/'research/deployment_safety_2026-11-25'))
from backup_cryptobase import connect,targets,write_json


async def main():
    conn=await connect(targets()['pgadmin-tunnel'])
    try:
        async with conn.transaction(isolation='repeatable_read',readonly=True):
            data={'identity':dict(await conn.fetchrow("SELECT current_database() AS database,current_timestamp AS snapshot_at,current_setting('transaction_read_only') AS read_only,current_setting('server_version') AS server_version"))}
            for t in ('virtual_trades','trading_pairs','pair_strategy_configs','runtime_state','strategy_change_events'):
                data[t]=[dict(r) for r in await conn.fetch('SELECT * FROM public."'+t+'"')]
        data['source_sha256']={str(p.relative_to(ROOT)):hashlib.sha256(p.read_bytes()).hexdigest() for folder in ('script','database') for p in (ROOT/folder).glob('*.py')}
        path=OUT/('database_snapshot_'+datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S%fZ')+'.json')
        write_json(path,data)
        from collections import Counter
        print(path);print(dict(Counter(r['status'] for r in data['virtual_trades'])))
    finally:await conn.close(timeout=3)


if __name__=='__main__':asyncio.run(main())

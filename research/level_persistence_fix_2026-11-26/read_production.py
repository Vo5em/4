"""Read-only evidence for NULL snapshot fields; no imports from application."""
import asyncio
import json
from datetime import datetime, timezone
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[2]
OUT = Path(__file__).resolve().parent
sys.path.insert(0,str(ROOT/'research/deployment_safety_2026-11-25'))
from backup_cryptobase import connect,targets,write_json


async def main():
    conn=await connect(targets()['pgadmin-tunnel'])
    try:
        async with conn.transaction(readonly=True,isolation='repeatable_read'):
            data={'identity':dict(await conn.fetchrow("SELECT current_database() AS database,current_timestamp AS snapshot_at,current_setting('transaction_read_only') AS read_only"))}
            data['trades']=[dict(r) for r in await conn.fetch("SELECT id,signal_id,strategy_id,symbol,side,status,wall_id,wall_price,created_at,opened_at,closed_at,historical_level_price,historical_level_type,historical_level_status,historical_level_detected_at,wall_level_distance_bps,strategy_metadata FROM public.virtual_trades ORDER BY id")]
            data['strategy_configs']=[dict(r) for r in await conn.fetch('SELECT * FROM public.pair_strategy_configs ORDER BY symbol')]
            data['columns']=[dict(r) for r in await conn.fetch("SELECT column_name,data_type,is_nullable FROM information_schema.columns WHERE table_schema='public' AND table_name='virtual_trades' ORDER BY ordinal_position")]
            data['runtime']=[dict(r) for r in await conn.fetch('SELECT * FROM public.runtime_state')]
            data['sessions']=[dict(r) for r in await conn.fetch("SELECT application_name,backend_start,state FROM pg_stat_activity WHERE datname=current_database() ORDER BY backend_start")]
        path=OUT/('production_readonly_'+datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S%fZ')+'.json')
        write_json(path,data)
        print(path)
        rows=data['trades']
        metadata=lambda r: json.loads(r['strategy_metadata']) if isinstance(r['strategy_metadata'],str) else r['strategy_metadata']
        print({'rows':len(rows),'missing_metadata_sql_or_json_null':sum(metadata(r) is None for r in rows),'null_level_price':sum(r['historical_level_price'] is None for r in rows),'first_created_at':str(min((r['created_at'] for r in rows),default=None)),'last_created_at':str(max((r['created_at'] for r in rows),default=None))})
    finally:
        await conn.close(timeout=3)


if __name__=='__main__':
    asyncio.run(main())

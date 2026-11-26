"""Capture canonical PostgreSQL JSON for exact settings guards. SELECT only."""
import asyncio
from datetime import datetime, timezone
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[2]
OUT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT / 'research/deployment_safety_2026-11-25'))
from backup_cryptobase import connect, targets, write_json

RESET_FIELDS = "ARRAY['balance_usdt','initial_balance_usdt','engine_mode','initialized','cancelled_trade_count','last_cancelled_cleanup_at','last_cancelled_cleanup_deleted','updated_at']::text[]"


async def main():
    connection = await connect(targets()['pgadmin-tunnel'])
    try:
        async with connection.transaction(readonly=True, isolation='repeatable_read'):
            await connection.execute("SET LOCAL TIME ZONE 'UTC'")
            data = {'snapshot_at_utc': str(await connection.fetchval('SELECT current_timestamp'))}
            data['trading_pairs'] = await connection.fetchval("SELECT coalesce(jsonb_agg(to_jsonb(t) ORDER BY symbol), '[]'::jsonb)::text FROM public.trading_pairs t")
            data['strategy_config'] = await connection.fetchval("SELECT coalesce(jsonb_agg(to_jsonb(t) - ARRAY['strategy_state','updated_at']::text[] ORDER BY symbol), '[]'::jsonb)::text FROM public.pair_strategy_configs t")
            data['global_settings'] = await connection.fetchval("SELECT (to_jsonb(t) - "+RESET_FIELDS+")::text FROM public.runtime_state t WHERE id=1")
            data['runtime_before'] = await connection.fetchval("SELECT to_jsonb(t)::text FROM public.runtime_state t WHERE id=1")
            data['startup_normalization_matches'] = await connection.fetchval("SELECT count(*) FROM public.trading_pairs WHERE min_wall_age_seconds<40 OR maker_fee_rate=0.0002 OR taker_fee_rate=0.00055")
            data['reset_privileges'] = [dict(r) for r in await connection.fetch("SELECT name, has_table_privilege(current_user, 'public.'||name, 'DELETE') AS can_delete, has_table_privilege(current_user, 'public.'||name, 'UPDATE') AS can_update FROM unnest(ARRAY['virtual_trades','manual_plan_blocks','runtime_state','pair_strategy_configs']) AS name")]
            path = OUT / ('settings_baseline_'+datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S%fZ')+'.json')
            write_json(path, data)
            print(path)
    finally:
        await connection.close(timeout=3)


if __name__ == '__main__':
    asyncio.run(main())

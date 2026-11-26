"""Read-only reset audit; save real schema, current rows and settings separately."""
import argparse
import asyncio
from datetime import datetime, timezone
import json
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[2]
OUT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT / 'research/deployment_safety_2026-11-25'))
from backup_cryptobase import connect, ident, targets, write_json


async def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--source', choices=('env', 'pgadmin-vps', 'pgadmin-tunnel'))
    args = parser.parse_args()
    available = targets()
    selected = {args.source: available[args.source]} if args.source else available
    result = {}
    for name, target in selected.items():
        conn = None
        status = {'host': target['host'], 'port': target['port'], 'database': target['database']}
        try:
            conn = await connect(target)
            async with conn.transaction(readonly=True, isolation='repeatable_read'):
                data = {'identity': dict(await conn.fetchrow(
                    "SELECT current_database() AS database, current_user AS username, "
                    "current_timestamp AS snapshot_at, current_setting('transaction_read_only') AS read_only, "
                    "current_setting('server_version') AS server_version, "
                    "inet_server_addr()::text AS server_address, inet_server_port() AS server_port"
                ))}
                data['columns'] = [dict(r) for r in await conn.fetch(
                    "SELECT table_schema,table_name,column_name,data_type,is_nullable,column_default "
                    "FROM information_schema.columns WHERE table_schema='public' ORDER BY table_name,ordinal_position"
                )]
                tables = [r['table_name'] for r in await conn.fetch(
                    "SELECT table_name FROM information_schema.tables WHERE table_schema='public' AND table_type='BASE TABLE' ORDER BY table_name"
                )]
                data['counts'] = {t: await conn.fetchval('SELECT count(*) FROM public.'+ident(t)) for t in tables}
                data['foreign_keys'] = [dict(r) for r in await conn.fetch(
                    "SELECT conrelid::regclass::text AS source, confrelid::regclass::text AS target, "
                    "conname, pg_get_constraintdef(oid) AS definition FROM pg_constraint "
                    "WHERE contype='f' ORDER BY 1,2,3"
                )]
                data['triggers'] = [dict(r) for r in await conn.fetch(
                    "SELECT c.relname AS table_name,t.tgname,pg_get_triggerdef(t.oid) AS definition "
                    "FROM pg_trigger t JOIN pg_class c ON c.oid=t.tgrelid "
                    "JOIN pg_namespace n ON n.oid=c.relnamespace WHERE n.nspname='public' AND NOT t.tgisinternal"
                )]
                data['settings_and_state'] = {}
                for table in ('trading_pairs', 'pair_strategy_configs', 'runtime_state'):
                    if table in tables:
                        data['settings_and_state'][table] = [dict(r) for r in await conn.fetch('SELECT * FROM public.'+ident(table))]
                if 'virtual_trades' in tables:
                    data['trade_status_counts'] = [dict(r) for r in await conn.fetch(
                        'SELECT status,count(*) AS count FROM public.virtual_trades GROUP BY status ORDER BY status'
                    )]
                data['sessions'] = [dict(r) for r in await conn.fetch(
                    "SELECT pid,datname,application_name,state,backend_type FROM pg_stat_activity "
                    "WHERE datname=current_database() ORDER BY pid"
                )]
                stamp = datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S%fZ')
                path = OUT / ('settings_and_database_'+name+'_'+stamp+'.json')
                write_json(path, data)
                status.update(connected=True, snapshot_file=str(path), counts=data['counts'], trade_status_counts=data.get('trade_status_counts'))
        except Exception as exc:
            status.update(connected=False, error_type=type(exc).__name__)
        finally:
            if conn:
                await conn.close(timeout=3)
        result[name] = status
    write_json(OUT / 'connection_result.json', result)
    print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == '__main__':
    asyncio.run(main())

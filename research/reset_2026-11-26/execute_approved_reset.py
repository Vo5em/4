"""User-approved atomic reset; never starts/stops bot or changes schema.

Default mode is read-only observation. --apply requires a verified final dump.
"""
import argparse
import asyncio
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[2]
OUT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT / 'research/deployment_safety_2026-11-25'))
from backup_cryptobase import connect, row_manifest, targets, write_json


async def snapshot(conn):
    return {
        'identity': dict(await conn.fetchrow("SELECT current_database() AS database, current_user AS username, current_timestamp AS checked_at")),
        'tables': await row_manifest(conn),
        'runtime': [dict(r) for r in await conn.fetch('SELECT * FROM public.runtime_state ORDER BY id')],
        'pairs': [dict(r) for r in await conn.fetch('SELECT * FROM public.trading_pairs ORDER BY symbol')],
        'configs': [dict(r) for r in await conn.fetch('SELECT * FROM public.pair_strategy_configs ORDER BY symbol')],
        'schema': [dict(r) for r in await conn.fetch("SELECT * FROM information_schema.columns WHERE table_schema='public' ORDER BY table_name,ordinal_position")],
        'statistics': dict(await conn.fetchrow("SELECT count(*) AS total_trades, count(*) FILTER(WHERE status='open') AS open, count(*) FILTER(WHERE status='pending') AS pending, count(*) FILTER(WHERE status='closed') AS closed, count(*) FILTER(WHERE status='cancelled') AS cancelled, coalesce(sum(profit_usdt),0) AS net_pnl, coalesce(sum(entry_fee_usdt),0) AS entry_fees, coalesce(sum(exit_fee_usdt),0) AS exit_fees, count(*) FILTER(WHERE status='closed' AND profit_usdt>0) AS wins, count(*) FILTER(WHERE status='closed' AND profit_usdt<0) AS losses FROM public.virtual_trades")),
    }


def approved_sql():
    sql = (OUT / 'prepared_reset.sql').read_text(encoding='utf-8')
    # Only the additional change explicitly authorised by the user: global 15.
    sql = sql.replace("-- SET LOCAL vnature.reset_approved = 'reset_virtual_1000_confirmed';", "SET LOCAL vnature.reset_approved = 'reset_virtual_1000_confirmed';")
    sql = sql.replace("'cancelled_trade_count','last_cancelled_cleanup_at','last_cancelled_cleanup_deleted','updated_at'];",
                      "'cancelled_trade_count','last_cancelled_cleanup_at','last_cancelled_cleanup_deleted','updated_at','max_open_trades'];")
    sql = sql.replace('before_runtime_settings IS DISTINCT FROM expected_global_settings THEN',
                      "before_runtime_settings IS DISTINCT FROM (expected_global_settings-'max_open_trades') THEN")
    sql = sql.replace('SET balance_usdt=1000, initial_balance_usdt=1000,',
                      'SET balance_usdt=1000, initial_balance_usdt=1000, max_open_trades=15,')
    sql = sql.replace('AND balance_usdt=1000 AND initial_balance_usdt=1000',
                      'AND balance_usdt=1000 AND initial_balance_usdt=1000 AND max_open_trades=15')
    if sql.count('max_open_trades=15') != 2 or sql.count("'max_open_trades'];") != 1:
        raise ValueError('Unexpected prepared SQL; abort before any change')
    sql = sql[sql.index("SET LOCAL lock_timeout"):]
    if not sql.rstrip().endswith('ROLLBACK;'):
        raise ValueError('Unexpected transaction ending')
    return sql.rstrip()[:-len('ROLLBACK;')]


def compare_settings(before, after):
    if before['pairs'] != after['pairs'] or before['schema'] != after['schema']:
        raise ValueError('Pair settings or schema changed')
    for old, new in zip(before['configs'], after['configs'], strict=True):
        if {k:v for k,v in old.items() if k!='strategy_state'} != {k:v for k,v in new.items() if k!='strategy_state'}:
            raise ValueError('Strategy configuration changed')
        state = json.loads(new['strategy_state']) if isinstance(new['strategy_state'],str) else new['strategy_state']
        if state != {}:
            raise ValueError('Scenario state not empty')
    changes = {'balance_usdt','initial_balance_usdt','max_open_trades','engine_mode','initialized',
               'cancelled_trade_count','last_cancelled_cleanup_at','last_cancelled_cleanup_deleted','updated_at'}
    old, = before['runtime']
    new, = after['runtime']
    if {k:v for k,v in old.items() if k not in changes} != {k:v for k,v in new.items() if k not in changes}:
        raise ValueError('Unexpected global setting change')
    if not (new['balance_usdt']==new['initial_balance_usdt']==1000 and new['max_open_trades']==15
            and new['engine_mode']=='stopped' and new['initialized'] is True and new['cancelled_trade_count']==0):
        raise ValueError('Wrong reset state')
    if any(after['statistics'].values()):
        raise ValueError('Trade statistics not zero')


async def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--apply', action='store_true')
    parser.add_argument('--backup-manifest', type=Path)
    args = parser.parse_args()
    conn = await connect(targets()['pgadmin-tunnel'])
    stamp = datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S%fZ')
    receipt = {'started_at_utc': stamp, 'phase':'read_only_preflight', 'committed':False}
    try:
        if not args.apply:
            observed = []
            for i in range(2):
                async with conn.transaction(readonly=True, isolation='repeatable_read'):
                    data = await snapshot(conn)
                    data['sessions'] = [dict(r) for r in await conn.fetch("SELECT pid,application_name,state,xact_start,backend_type FROM pg_stat_activity WHERE datname=current_database() AND pid<>pg_backend_pid() ORDER BY pid")]
                observed.append(data)
                if i==0:
                    await asyncio.sleep(8)
            stable = observed[0]['tables']==observed[1]['tables']
            write_json(OUT / ('stopped_preflight_'+stamp+'.json'), {'stable_during_observation':stable, 'observations':observed})
            print(json.dumps({'stable_during_8_seconds':stable,'runtime':observed[-1]['runtime'],
                              'statistics':observed[-1]['statistics'],'sessions':observed[-1]['sessions']},default=str,indent=2))
            return 0 if stable else 1

        if not args.backup_manifest:
            raise ValueError('A verified FINAL backup manifest is required')
        manifest = json.loads(args.backup_manifest.read_text(encoding='utf-8'))
        if manifest['status']!='verified_archive_not_restore_tested' or any(manifest[k]!=0 for k in ('pg_dump_exit_code','toc_exit_code','full_decode_exit_code')):
            raise ValueError('Unverified backup')
        archive = Path(manifest['archive'])
        if hashlib.sha256(archive.read_bytes()).hexdigest()!=manifest['sha256']:
            raise ValueError('Backup hash mismatch')
        sql = approved_sql()
        (OUT / ('approved_reset_executed_'+stamp+'.sql')).write_text('BEGIN;\nSET TRANSACTION READ WRITE;\n'+sql+'\nCOMMIT;\n',encoding='utf-8')
        receipt['backup_manifest']=str(args.backup_manifest.resolve())
        receipt['backup_sha256']=manifest['sha256']
        async with conn.transaction(isolation='repeatable_read'):
            # Override read-only only inside this explicitly approved transaction.
            await conn.execute('SET TRANSACTION READ WRITE')
            await conn.execute("SET LOCAL lock_timeout='5s'")
            await conn.execute("SET LOCAL statement_timeout='60s'")
            await conn.execute("SET LOCAL TIME ZONE 'UTC'")
            await conn.execute('LOCK TABLE public.manual_plan_blocks, public.virtual_trades, public.runtime_state, public.pair_strategy_configs, public.trading_pairs, public.market_prices, public.strategy_change_events IN ACCESS EXCLUSIVE MODE')
            before = await snapshot(conn)
            if before['identity']['database']!='cryptobase' or before['tables']!=manifest['tables']:
                raise ValueError('Database changed since final backup, or wrong database')
            write_json(OUT / ('immediately_before_reset_'+stamp+'.json'),before)
            receipt['phase']='executing_atomic_reset'
            await conn.execute(sql)
            after = await snapshot(conn)
            compare_settings(before,after)
            write_json(OUT / ('checked_before_commit_'+stamp+'.json'),after)
            receipt['phase']='committing'
        receipt['committed']=True
        receipt['phase']='committed_readback'
        async with conn.transaction(readonly=True,isolation='repeatable_read'):
            actual = await snapshot(conn)
        compare_settings(before,actual)
        write_json(OUT / ('after_commit_'+stamp+'.json'),actual)
        receipt.update(phase='verified_after_commit', statistics=actual['statistics'], runtime=actual['runtime'],
                       all_15_pair_settings_identical=True, strategy_configurations_preserved=True, schema_unchanged=True)
        print(json.dumps(receipt,default=str,indent=2))
        return 0
    except Exception as exc:
        receipt.update(error_type=type(exc).__name__, error=str(exc))
        # No retry after a failed/uncertain COMMIT. No fallback deletes.
        print(json.dumps(receipt,default=str,indent=2))
        return 1
    finally:
        if args.apply:
            write_json(OUT / ('execution_receipt_'+stamp+'.json'),receipt)
        await conn.close(timeout=3)


if __name__=='__main__':
    raise SystemExit(asyncio.run(main()))

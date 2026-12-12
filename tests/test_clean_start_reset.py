"""Rehearse only on a fresh localhost *_test restore, never on production."""
import asyncio
from copy import deepcopy
import json
import os
from pathlib import Path
import subprocess
import unittest
from unittest.mock import patch
from uuid import uuid4

import asyncpg
from sqlalchemy.ext.asyncio import create_async_engine,async_sessionmaker
from database import models,request as repository

ROOT=Path(__file__).resolve().parents[1]
SQL_PATH=ROOT/'research/clean_start_2026-12-12/prepared_reset.sql'


@unittest.skipUnless(os.getenv('CLEAN_RESET_TEST_DUMP'),'Opt in with verified local dump for isolated reset rehearsal')
class CleanStartPostgresTests(unittest.TestCase):
    def exercise(self,mode):
        async def run():
            archive=Path(os.environ['CLEAN_RESET_TEST_DUMP']).resolve()
            self.assertTrue(archive.is_file())
            # Hard-coded local endpoint and a new unpredictable DB name only.
            name='clean_start_'+uuid4().hex+'_test'
            c=await asyncpg.connect(host='127.0.0.1',port=65439,user='atr_test_admin',database='postgres')
            try:await c.execute('CREATE DATABASE '+name)
            finally:await c.close()
            restore=subprocess.run(['C:/Program Files/PostgreSQL/18/bin/pg_restore.exe',
                '--exit-on-error','--no-owner','--no-privileges','-d',
                f'postgresql://atr_test_admin@127.0.0.1:65439/{name}',str(archive)],capture_output=True)
            self.assertEqual(restore.returncode,0,restore.stderr.decode(errors='replace'))
            c=await asyncpg.connect(host='127.0.0.1',port=65439,user='atr_test_admin',database=name,
                                   server_settings={'TimeZone':'UTC'})
            async def snapshot():
                result={}
                for t in ('virtual_trades','manual_plan_blocks','pair_strategy_configs','trading_pairs',
                          'runtime_state','market_prices','strategy_change_events'):
                    result[t]=[json.loads(r['doc']) for r in await c.fetch('SELECT to_jsonb(t)::text doc FROM public.'+t+' t ORDER BY to_jsonb(t)::text COLLATE "C"')]
                return result
            sql=SQL_PATH.read_text(encoding='utf-8')
            self.assertTrue(sql.rstrip().endswith('ROLLBACK;'))
            body=sql.replace('BEGIN;','',1).rstrip().removesuffix('ROLLBACK;')
            before=await snapshot()
            deps=[dict(r) for r in await c.fetch("SELECT conname,conrelid::regclass::text table_name,pg_get_constraintdef(oid) definition FROM pg_constraint WHERE contype='f' AND confrelid IN ('public.virtual_trades'::regclass,'public.manual_plan_blocks'::regclass)")]
            if mode!='apply':
                expected='Unknown strategy-state keys' if mode=='unknown-state' else 'Reset not authorized'
                with self.assertRaisesRegex(asyncpg.PostgresError,expected):
                    async with c.transaction():
                        if mode=='unknown-state':
                            await c.execute("SELECT set_config('bot.clean_reset_authorized','clean_virtual_1000',true)")
                            await c.execute("SELECT set_config('bot.clean_reset_database',$1,true)",name)
                            await c.execute("UPDATE public.pair_strategy_configs SET strategy_state=(strategy_state::jsonb || '{\"atr_reference_do_not_erase\":1}'::jsonb)::json WHERE symbol='BTCUSDT'")
                        await c.execute(body)
                self.assertEqual(await snapshot(),before)
                await c.close()
                print('Clean reset guard preserved all rows:',mode,name)
                return
            async with c.transaction():
                await c.execute("SELECT set_config('bot.clean_reset_authorized','clean_virtual_1000',true)")
                await c.execute("SELECT set_config('bot.clean_reset_database',$1,true)",name)
                await c.execute(body)
            after=await snapshot()
            self.assertEqual(after['virtual_trades'],[]);self.assertEqual(after['manual_plan_blocks'],[])
            for table in ('trading_pairs','market_prices','strategy_change_events'):
                self.assertEqual(after[table],before[table],table)
            for a,b in zip(before['pair_strategy_configs'],after['pair_strategy_configs']):
                self.assertEqual(b['strategy_state'],{})
                self.assertEqual({k:v for k,v in a.items() if k!='strategy_state'},
                                 {k:v for k,v in b.items() if k!='strategy_state'})
            await c.close()
            # Real startup loader AND real ORM bootstrap on the isolated DB.
            from run import build_runtime
            db=create_async_engine(f'postgresql+asyncpg://atr_test_admin@127.0.0.1:65439/{name}')
            sessions=async_sessionmaker(db,expire_on_commit=False)
            try:
                with (patch.object(models,'engine',db),patch.object(repository,'engine',db),
                      patch.object(repository,'async_session',sessions),patch('run._symbols_from_environment',return_value=[])):
                    runtime,initialized=await build_runtime()
                    stats=runtime.engine.get_status()
                    self.assertTrue(initialized);self.assertEqual(runtime.engine.mode.value,'stopped')
                    self.assertEqual(len(runtime.engine.pair_settings),15)
                    for field in ('balance_usdt','equity_usdt','available_balance_usdt'):self.assertEqual(stats[field],1000,field)
                    for field in ('total_profit_usdt','weekly_profit_usdt','wins','losses','closed_trades',
                                  'open_trades','pending_trades','win_rate_percent','total_return_percent',
                                  'unrealized_profit_usdt','reserved_margin_usdt'):self.assertEqual(stats[field],0,field)
                    self.assertEqual(stats['max_open_trades'],15)
                    self.assertEqual(runtime.engine.trading_settings.stake_usdt,30)
                    self.assertEqual(runtime.engine.trading_settings.leverage,25)
                    for s in runtime.engine.pair_settings:
                        state=runtime.engine.export_strategy_states(s)['false_breakout']
                        self.assertEqual(state['scenarios'],{})
                        self.assertEqual(state['counters'],{})
                        self.assertEqual(runtime.engine.pair_settings[s].maker_fee_rate,.00036)
                    # A second full loader proves reset survives a process restart.
                    restarted,_=await build_runtime()
                    self.assertEqual(restarted.engine.trade_manager.trades,[])
                    self.assertEqual(restarted.engine.trade_manager.balance_usdt,1000)
            finally:await db.dispose()
            c=await asyncpg.connect(host='127.0.0.1',port=65439,user='atr_test_admin',database=name,
                                   server_settings={'TimeZone':'UTC'})
            final=await snapshot();await c.close()
            for table in ('trading_pairs','pair_strategy_configs','market_prices','strategy_change_events'):
                self.assertEqual(final[table],after[table],table+' changed at startup')
            c=await asyncpg.connect(host='127.0.0.1',port=65439,user='atr_test_admin',database=name)
            try:
                async with c.transaction(readonly=True):
                    await c.execute((SQL_PATH.parent/'verification.sql').read_text(encoding='utf-8'))
                start=(SQL_PATH.parent/'prepared_start.sql').read_text(encoding='utf-8')
                start=start.replace('BEGIN;','',1).rstrip().removesuffix('ROLLBACK;')
                with self.assertRaisesRegex(asyncpg.PostgresError,'not authorized'):
                    async with c.transaction():await c.execute(start)
                async with c.transaction():
                    await c.execute("SELECT set_config('bot.clean_start_authorized','start_clean_virtual',true)")
                    await c.execute("SELECT set_config('bot.clean_reset_database',$1,true)",name)
                    await c.execute(start)
                self.assertEqual(await c.fetchval('SELECT engine_mode FROM public.runtime_state'),'running')
                self.assertEqual(await c.fetchval('SELECT count(*) FROM public.virtual_trades'),0)
            finally:await c.close()
            evidence={'local_database':name,'archive':str(archive),'before_trades':len(before['virtual_trades']),
                'before_scenario_statuses':{},'after_trades':0,'after_scenarios':0,'after_balance':'1000.00000000',
                'settings_and_startup_preserved':True,'verification_sql_passed':True,
                'prepared_start_guard_and_activation_passed':True,'foreign_keys':deps,'startup_statistics':stats}
            for row in before['pair_strategy_configs']:
                for sc in ((row['strategy_state']or{}).get('false_breakout')or{}).get('scenarios',{}).values():
                    status=sc.get('status');evidence['before_scenario_statuses'][status]=evidence['before_scenario_statuses'].get(status,0)+1
            (ROOT/'research/clean_start_2026-12-12/local_reset_evidence.json').write_text(json.dumps(evidence,default=str,indent=2),encoding='utf-8')
            print('Clean reset + real ORM startup evidence:',name)
        asyncio.run(run())

    def test_reset_and_actual_ORM_startup_twice(self):self.exercise('apply')
    def test_no_approval_no_rows_changed(self):self.exercise('no-approval')
    def test_unknown_state_aborts_and_rolls_back(self):self.exercise('unknown-state')

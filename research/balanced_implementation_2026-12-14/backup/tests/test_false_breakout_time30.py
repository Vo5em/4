"""Frozen30-minute exits: real engine, persistence, legacy and close races."""
import asyncio
from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
from datetime import timedelta
import json,os
from pathlib import Path
from threading import Barrier
from unittest.mock import patch
import unittest

from tests.test_atr_exits import ExitHarness
from tests.test_atr_geometry import Clock,T0,REFERENCE_PAIRS,repository
from script.atr_exits import CONFIG,freeze_exit_policy,_digest
from script.trade_manager import TradeManager

class Time30Tests(ExitHarness):
    def opened(self,side='sell',symbol='BTCUSDT'):
        Clock.fixed=T0;e,w,g,_=self.engine(symbol,side=side);p,sc=self.pending(e,w)
        self.tick(e,w,sc['point_1']);self.assertEqual(p['status'],'open')
        return e,w,p

    def test_limit_is_frozen_for_all15(self):
        for symbol in REFERENCE_PAIRS:
            policy=freeze_exit_policy(self.geometry(symbol))
            self.assertEqual(policy['max_holding_seconds'],1800)
            self.assertEqual([policy['k_tp'],policy['k_sl']],CONFIG['pairs'][symbol])

    def test_timer_starts_at_actual_entry_not_P1_or_scenario(self):
        e,w,g,_=self.engine();p,sc=self.pending(e,w)
        Clock.fixed+=timedelta(seconds=590);self.tick(e,w,sc['point_1'])
        self.assertEqual(p['status'],'open');opened=p['opened_at']
        Clock.fixed=opened+timedelta(seconds=1799,microseconds=999999)
        self.assertEqual(e.trade_manager.on_price(p['symbol'],p['entry_fill_price']),[])
        Clock.fixed=opened+timedelta(seconds=1800)
        event,=e.trade_manager.on_price(p['symbol'],p['entry_fill_price'])
        self.assertEqual(event['trade']['close_reason'],'TIME30');self.assertEqual(p['closed_at'],Clock.fixed)

    def test_barriers_before_and_exactly_at_deadline_both_sides(self):
        for side in ['buy','sell']:
            for seconds in [1799,1800]:
                for field,reason in [('take_profit','TAKE_PROFIT'),('stop_loss','STOP_LOSS')]:
                    with self.subTest(side=side,seconds=seconds,field=field):
                        e,w,p=self.opened(side);Clock.fixed=p['opened_at']+timedelta(seconds=seconds)
                        event,=e.trade_manager.on_price(p['symbol'],p[field])
                        self.assertEqual(event['trade']['close_reason'],reason)

    def test_after_deadline_barrier_is_TIME30_at_actual_quote_and_time(self):
        for side in ['buy','sell']:
            e,w,p=self.opened(side);opened=p['opened_at'];Clock.fixed=opened+timedelta(seconds=1807)
            exit_price=p['take_profit'];event,=e.trade_manager.on_price(p['symbol'],exit_price)
            self.assertEqual(p['close_reason'],'TIME30');self.assertEqual(p['exit_price'],exit_price)
            self.assertEqual(p['closed_at'],Clock.fixed);self.assertEqual(p['strategy_metadata']['time_exit']['execution_delay_seconds'],7)
            gross=750*(exit_price/p['entry_fill_price']-1)*(1 if side=='buy' else -1)
            fee=.27+750*exit_price/p['entry_fill_price']*.00036
            self.assertAlmostEqual(p['profit_usdt'],gross-fee);self.assertAlmostEqual(e.trade_manager.balance_usdt,1000+p['profit_usdt'])

    def test_old_cached_price_does_not_fake_deadline_execution(self):
        e,w,p=self.opened();opened=p['opened_at'];Clock.fixed=opened+timedelta(seconds=1805)
        self.assertEqual(e.trade_manager.on_price(p['symbol'],p['entry_fill_price'],price_at=opened+timedelta(seconds=1799)),[])
        Clock.fixed+=timedelta(seconds=1);e.trade_manager.on_price(p['symbol'],p['entry_fill_price'],price_at=Clock.fixed)
        self.assertEqual(p['close_reason'],'TIME30');self.assertEqual(p['closed_at'],Clock.fixed)

    def test_delayed_pre_deadline_barrier_keeps_observed_chronology(self):
        e,w,p=self.opened();opened=p['opened_at'];Clock.fixed=opened+timedelta(seconds=1805)
        e.trade_manager.on_price(p['symbol'],p['take_profit'],price_at=opened+timedelta(seconds=1799))
        self.assertEqual(p['close_reason'],'TAKE_PROFIT');self.assertEqual(p['closed_at'],Clock.fixed)

    def test_open_restart_frozen_limit_and_single_close(self):
        e,w,p=self.opened();saved=deepcopy(p);balance=e.trade_manager.balance_usdt
        changed=deepcopy(CONFIG);changed['max_holding_seconds']=9999;changed['pairs']['BTCUSDT']=['90','80']
        with patch.dict(CONFIG,changed):
            manager=TradeManager(e.trading_settings);manager.restore_state([saved],balance)
            Clock.fixed=p['opened_at']+timedelta(seconds=1810);event,=manager.on_price(p['symbol'],p['entry_fill_price'])
            self.assertEqual(event['trade']['close_reason'],'TIME30')
            self.assertEqual(event['trade']['take_profit'],p['take_profit']);self.assertAlmostEqual(manager.balance_usdt,999.46)
            closed=deepcopy(event['trade']);manager.restore_state([closed],manager.balance_usdt)
            self.assertEqual(manager.on_price(p['symbol'],p['entry_fill_price']),[]);self.assertAlmostEqual(manager.balance_usdt,999.46)

    def test_old_observing_pending_and_open_keep_old_policy_after_restart(self):
        original_freeze=freeze_exit_policy
        old=json.loads((Path(__file__).parents[1]/'research/atr_net_533_2026-12-12/current_configuration.json').read_text())
        def legacy_freeze(g):
            value=original_freeze(g);value.pop('max_holding_seconds');value.pop('snapshot_sha256');return {**value,'snapshot_sha256':_digest(value)}
        with patch.dict(CONFIG,old),patch('script.strategies.freeze_exit_policy',legacy_freeze):
            e,w,g,_=self.engine('OPUSDT');self.tick(e,w,99.9)
            state=e.export_strategy_states('OPUSDT');sc=next(iter(state['false_breakout']['scenarios'].values()))
            self.assertEqual(sc['exit_policy']['k_tp'],'0.36')
        r,w2,_,_=self.engine('OPUSDT',2,state={'OPUSDT':state})
        self.tick(r,w2,99.9);self.tick(r,w2,sc['point_1']);self.tick(r,w2,sc['point_2'])
        p,=r.trade_manager.get_pending_trades();old_policy=deepcopy(p['strategy_metadata']['scenario']['exit_policy'])
        saved=deepcopy(p);r.trade_manager.restore_state([saved],1000,{'OPUSDT':sc['point_2']})
        self.tick(r,w2,sc['point_2']);self.tick(r,w2,sc['point_1']);p,=r.trade_manager.get_open_trades()
        self.assertEqual(p['strategy_metadata']['scenario']['exit_policy'],old_policy)
        manager=TradeManager(r.trading_settings);manager.restore_state([deepcopy(p)],r.trade_manager.balance_usdt)
        Clock.fixed=p['opened_at']+timedelta(seconds=1900)
        self.assertEqual(manager.on_price('OPUSDT',p['entry_fill_price']),[])
        self.assertIsNone(manager._holding_deadline(manager.trades[0]))

    def test_TIME30_manual_close_race_charges_once(self):
        for _ in range(10):
            e,w,p=self.opened();Clock.fixed=p['opened_at']+timedelta(seconds=1800);barrier=Barrier(2)
            def timed():barrier.wait();return e.trade_manager.on_price(p['symbol'],p['entry_fill_price'])
            def manual():barrier.wait();event=e.trade_manager.close_trade(p['signal_id'],p['entry_fill_price']);return [event] if event else []
            with ThreadPoolExecutor(max_workers=2) as pool:
                a=pool.submit(timed);b=pool.submit(manual);events=a.result()+b.result()
            self.assertEqual(len(events),1);self.assertEqual(p['status'],'closed');self.assertAlmostEqual(e.trade_manager.balance_usdt,999.46)


@unittest.skipUnless(os.getenv('ATR_TEST_DATABASE_URL'),'Requires isolated local PostgreSQL')
class Time30PostgresTests(ExitHarness):
    def test_all15_PENDING_OPEN_restart_TIME30_postgres_roundtrip(self):
        from sqlalchemy import select,text,func
        from sqlalchemy.engine import make_url
        from sqlalchemy.ext.asyncio import create_async_engine,async_sessionmaker
        from database.models import Base,RuntimeState,VirtualTrade
        from uuid import uuid4
        url=make_url(os.environ['ATR_TEST_DATABASE_URL'])
        self.assertIn(url.host,('localhost','127.0.0.1'));self.assertEqual(url.port,65439)
        self.assertTrue(url.database.endswith('_test'))
        async def exercise():
            db=create_async_engine(url);schema='time30_'+uuid4().hex
            try:
                async with db.begin() as c:await c.execute(text(f'CREATE SCHEMA "{schema}"'))
                scoped=db.execution_options(schema_translate_map={None:schema})
                async with scoped.begin() as c:await c.run_sync(Base.metadata.create_all)
                sessions=async_sessionmaker(scoped,expire_on_commit=False)
                async with sessions() as session:
                    session.add(RuntimeState(id=1,balance_usdt=1000,initial_balance_usdt=1000,stake_usdt=30,default_leverage=25,max_open_trades=15,engine_mode='running',initialized=True));await session.commit()
                async def tick(e,w,price,s):
                    self.record_tick(e,w,price,s);return await e.process_market_update(s,price,[w],(),[w],event_source='ticker')
                async def load(signal):
                    async with sessions() as session:return repository._trade_dict(await session.scalar(select(VirtualTrade).where(VirtualTrade.signal_id==signal)))
                with patch.object(repository,'async_session',sessions):
                    for i,s in enumerate(REFERENCE_PAIRS):
                        Clock.fixed=T0;side='buy' if i%2 else 'sell';e,w,g,_=self.engine(s,side=side,repo=repository)
                        await tick(e,w,99.9 if side=='sell' else 100.1,s)
                        sc=next(iter(e.export_strategy_states(s)['false_breakout']['scenarios'].values()))
                        Clock.fixed+=timedelta(seconds=1);await tick(e,w,sc['point_1'],s)
                        Clock.fixed+=timedelta(seconds=1);await tick(e,w,sc['point_2'],s)
                        p,=e.trade_manager.get_pending_trades();saved=await load(p['signal_id'])
                        self.assertEqual(saved['status'],'pending');self.assertEqual(saved['strategy_metadata']['scenario']['exit_policy']['max_holding_seconds'],1800)
                        await tick(e,w,sc['point_1'],s);opened=await load(p['signal_id'])
                        self.assertEqual(opened['status'],'open');self.assert_levels(opened,g,opened['entry_fill_price'])
                        e.trade_manager.restore_state([opened],e.trade_manager.balance_usdt)
                        Clock.fixed=opened['opened_at']+timedelta(seconds=1805)
                        await tick(e,w,opened['entry_fill_price'],s);closed=await load(p['signal_id'])
                        self.assertEqual(closed['status'],'closed');self.assertEqual(closed['close_reason'],'TIME30');self.assertEqual(closed['closed_at'],Clock.fixed)
                        self.assertAlmostEqual(closed['profit_usdt'],-.54);self.assertAlmostEqual(closed['entry_fee_usdt'],.27);self.assertAlmostEqual(closed['exit_fee_usdt'],.27)
                        self.assertEqual(closed['strategy_metadata']['scenario'],opened['strategy_metadata']['scenario'])
                        self.assertEqual(closed['strategy_metadata']['time_exit']['execution_delay_seconds'],5)
                        before=e.trade_manager.balance_usdt;await tick(e,w,opened['entry_fill_price'],s);self.assertEqual(e.trade_manager.balance_usdt,before)
                async with scoped.connect() as c:
                    self.assertEqual(await c.scalar(select(func.count()).select_from(VirtualTrade)),15)
                print('TIME30 PostgreSQL evidence schema:',schema)
            finally:await db.dispose()
        asyncio.run(exercise())

if __name__=='__main__':unittest.main(verbosity=2)

"""Individual absolute ATR exits and ordinary statistics; no production access."""
import asyncio
from copy import deepcopy
import csv
from dataclasses import replace
from datetime import timedelta
from decimal import Decimal, ROUND_CEILING, ROUND_FLOOR
import json
import os
from pathlib import Path
import unittest
from unittest.mock import patch

from tests.test_atr_geometry import ATRHarness, Clock, T0, pair, repository
from script.atr_geometry import REFERENCE_PAIRS, validate_frozen_trade, restore_frozen_pending_bps, ATRGeometryError
from script.atr_exits import CONFIG, freeze_exit_policy, policy_levels
from script.settings import TradingSettings
from script.trade_manager import TradeManager

class ExitHarness(ATRHarness):
    def assert_levels(self, trade, geometry, anchor):
        policy = trade['strategy_metadata']['scenario']['exit_policy']
        self.assertEqual(policy['atr_price'], str(geometry.atr_price))
        tp, sl = map(Decimal, CONFIG['pairs'][trade['symbol']])
        entry, tick = Decimal(str(anchor)), Decimal(str(trade['tick_size']))
        atr = Decimal(str(geometry.atr_price))
        if trade['side'] == 'long':
            expected_tp = ((entry+tp*atr)/tick).to_integral_value(rounding=ROUND_CEILING)*tick
            expected_sl = ((entry-sl*atr)/tick).to_integral_value(rounding=ROUND_FLOOR)*tick
        else:
            expected_tp = ((entry-tp*atr)/tick).to_integral_value(rounding=ROUND_FLOOR)*tick
            expected_sl = ((entry+sl*atr)/tick).to_integral_value(rounding=ROUND_CEILING)*tick
        self.assertEqual(Decimal(str(trade['take_profit'])), expected_tp)
        self.assertEqual(Decimal(str(trade['stop_loss'])), expected_sl)


class ATRExitTests(ExitHarness):
    def test_observing_policy_is_frozen_before_pending_and_live_config_change(self):
        e,w,g,_=self.engine('OPUSDT')
        self.tick(e,w,99.9)
        state=e.export_strategy_states('OPUSDT')
        sc=next(iter(state['false_breakout']['scenarios'].values()))
        frozen=deepcopy(sc['exit_policy'])
        r,w2,_,_=self.engine('OPUSDT',2,state={'OPUSDT':state})
        changed=deepcopy(CONFIG);changed['pairs']['OPUSDT']=['9','8']
        with patch.dict(CONFIG,changed):
            self.tick(r,w2,99.9);self.tick(r,w2,sc['point_1']);self.tick(r,w2,sc['point_2'])
        p,=r.trade_manager.get_pending_trades()
        self.assertEqual(p['strategy_metadata']['scenario']['exit_policy'],frozen)
        self.assert_levels(p,g,sc['point_1'])

    def test_config_matches_all15_fee72_research_rows(self):
        path = Path(__file__).resolve().parents[1]/'research/atr_net_533_time30_2026-12-12/candidate_parameters.json'
        research = json.loads(path.read_text())
        rows = research['variants']['robust']
        self.assertEqual(Decimal(str(research['fee_bps'])), Decimal('7.2'))
        self.assertEqual(len(rows), 15)
        self.assertEqual(set(CONFIG['pairs']), set(REFERENCE_PAIRS))
        for symbol,r in rows.items():
            self.assertEqual(tuple(map(Decimal,CONFIG['pairs'][symbol])),
                             (Decimal(r['k_tp']),Decimal(r['k_sl'])))
        self.assertEqual(CONFIG['max_holding_seconds'],1800)
        self.assertNotIn('false_breakout_exit_experiment_id',vars(TradingSettings()))

    def test_all15_both_sides_pending_actual_fill_and_unchanged_other_geometry(self):
        for symbol in REFERENCE_PAIRS:
            for side in ('buy','sell'):
                for scale in (.5, 1.8561794398258753, 4):
                    with self.subTest(symbol=symbol, side=side, scale=scale):
                        Clock.fixed = T0
                        e,w,g,_ = self.engine(symbol,scale,side)
                        pending,sc = self.pending(e,w)
                        original = deepcopy(pending['strategy_metadata']['scenario'])
                        self.assert_levels(pending,g,sc['point_1'])
                        for field in ('take_profit_bps','stop_loss_bps'):
                            self.assertEqual(pending[field],sc[field])
                        self.assertEqual(sc['atr_geometry'],g.as_metadata())
                        for k in ('stake_usdt','leverage','max_open_trades'):
                            self.assertEqual(getattr(e.trading_settings,k),dict(stake_usdt=30,leverage=25,max_open_trades=15)[k])
                        # A gap through P1 must retain absolute ATR distances.
                        fill = sc['point_1'] + (.03 if side=='buy' else -.03)
                        self.tick(e,w,fill)
                        self.assertEqual(pending['status'],'open')
                        self.assert_levels(pending,g,fill)
                        self.assertEqual(pending['position_notional_usdt'],750)
                        self.assertEqual(pending['applied_fee_rate'],.00036)
                        self.assertEqual(pending['entry_fee_usdt'],.27)
                        self.assertEqual(pending['strategy_metadata']['scenario'],original)
                        validate_frozen_trade(pending)

    def test_narrow_BTC_OP_and_exact_tick_boundary(self):
        for symbol,price,tick,atr in [('BTCUSDT','47000','.1','20'),('OPUSDT','.06','.00001','.0004')]:
            policy = dict(k_tp=CONFIG['pairs'][symbol][0],
                          k_sl=CONFIG['pairs'][symbol][1],atr_price=atr)
            for side in ('long','short'):
                levels = policy_levels(policy,side=side,entry_price=price,tick_size=tick)
                raw = Decimal(policy['k_sl'])*Decimal(atr)
                actual = abs(levels['stop_loss']-Decimal(price))
                self.assertGreaterEqual(actual,raw)
                self.assertLess(actual-raw,Decimal(tick))
                self.assertEqual(levels['stop_loss']%Decimal(tick),0)
        self.assertEqual(policy_levels(dict(k_tp='2.5',k_sl='.15',atr_price='20'),
            side='long',entry_price='47000',tick_size='.1')['stop_loss'],Decimal('46997.0'))

    def test_legacy_saved_scenario_keeps_original_exits(self):
        e,w,g,_ = self.engine()
        self.tick(e,w,99.9)
        state = e.export_strategy_states('BTCUSDT')
        # Emulate an actual pre-update persisted scenario with no exit policy.
        for item in state['false_breakout']['scenarios'].values():item.pop('exit_policy',None)
        r,w2,_,_ = self.engine(scale=2,state={'BTCUSDT':state})
        old_sc = next(iter(state['false_breakout']['scenarios'].values()))
        self.tick(r,w2,99.9)  # establish a real pre-P1 price after restart
        self.tick(r,w2,old_sc['point_1']); self.tick(r,w2,old_sc['point_2'])
        p,=r.trade_manager.get_pending_trades()
        self.assertNotIn('experiment_id',p['strategy_metadata'])
        self.assertNotIn('exit_policy',p['strategy_metadata']['scenario'])
        self.assertEqual(p['take_profit_bps'],dict(g.applied_parameters)['false_breakout_take_profit_bps'])

    def test_pending_restart_and_new_ATR_keeps_old_snapshot(self):
        e,w,g,_=self.engine('OPUSDT',1.8561794398258753)
        p,sc=self.pending(e,w)
        saved=deepcopy(p)
        for field in ('take_profit_bps','stop_loss_bps'):
            saved[field]=round(saved[field],8)
        r,w2,new,_=self.engine('OPUSDT',4,state={'OPUSDT':e.export_strategy_states('OPUSDT')})
        r.trade_manager.restore_state([saved],e.trade_manager.balance_usdt,{'OPUSDT':sc['point_2']})
        self.tick(r,w2,sc['point_2']);self.tick(r,w2,sc['point_1'])
        opened,=r.trade_manager.get_open_trades()
        self.assert_levels(opened,g,sc['point_1'])
        frozen=deepcopy(opened['strategy_metadata'])
        r.trade_manager.restore_state([deepcopy(opened)],r.trade_manager.balance_usdt)
        self.tick(r,w2,opened['take_profit'])
        self.assertEqual(r.trade_manager.trades[0]['status'],'closed')
        self.assertEqual(r.trade_manager.trades[0]['strategy_metadata']['scenario'],frozen['scenario'])

    def test_corrupt_policy_cannot_fallback_to_live_settings(self):
        e,w,g,_=self.engine();p,sc=self.pending(e,w)
        p['strategy_metadata']['scenario']['exit_policy']['k_sl']='99'
        with self.assertRaises(ATRGeometryError):restore_frozen_pending_bps(p)
        self.tick(e,w,sc['point_1'])
        self.assertEqual(p['status'],'cancelled')
        self.assertEqual(p['close_reason'],'INVALID_TRADE_LEVELS')

    def test_wide_SL_realized_loss_and_both_fees_unchanged(self):
        for side in ('buy','sell'):
            e,w,g,_=self.engine('SOLUSDT',4,side);p,sc=self.pending(e,w)
            self.tick(e,w,sc['point_1']);fill=p['entry_fill_price']
            exit_price=p['stop_loss']+(-.1 if side=='buy' else .1)
            self.tick(e,w,exit_price)
            self.assertEqual(p['status'],'closed')
            gross=750*(exit_price/fill-1)*(1 if side=='buy' else -1)
            fee=.27+750*exit_price/fill*.00036
            self.assertAlmostEqual(p['profit_usdt'],gross-fee)
            self.assertLess(p['profit_usdt'],-.54)
            self.assertAlmostEqual(e.trade_manager.balance_usdt,1000+p['profit_usdt'])

    def test_ordinary_statistics_and_clean_restore_balance_margin_limits(self):
        e,w,g,_=self.engine();p,sc=self.pending(e,w)
        self.tick(e,w,sc['point_1']);self.tick(e,w,p['take_profit'])
        manager=e.trade_manager
        self.assertEqual(manager.get_statistics()['closed_trades'],1)
        self.assertEqual(manager.get_statistics()['total_profit_usdt'],p['profit_usdt'])
        self.assertEqual(manager.get_pair_statistics('BTCUSDT')['closed_trades'],1)
        self.assertNotIn('experiment_id',p['strategy_metadata'])
        self.assertNotIn('experiment_id',p['strategy_metadata']['scenario'])
        manager.restore_state([],1000,{})
        stats=manager.get_statistics()
        for key in ('closed_trades','open_trades','pending_trades','total_profit_usdt',
                    'weekly_profit_usdt','wins','losses','win_rate_percent','total_return_percent',
                    'reserved_margin_usdt','unrealized_profit_usdt'):
            self.assertEqual(stats[key],0,key)
        for key in ('balance_usdt','equity_usdt','available_balance_usdt'):
            self.assertEqual(stats[key],1000,key)
        self.assertEqual(stats['max_open_trades'],15)


@unittest.skipUnless(os.getenv('ATR_TEST_DATABASE_URL'),'Requires isolated local PostgreSQL')
class ATRExitPostgresTests(ExitHarness):
    def test_all15_real_engine_scenario_pending_restart_open_closed_and_NULL_protection(self):
        from sqlalchemy import select,text,func
        from sqlalchemy.engine import make_url
        from sqlalchemy.ext.asyncio import create_async_engine,async_sessionmaker
        from database.models import Base,RuntimeState,VirtualTrade,PairStrategyConfig
        from uuid import uuid4
        url=make_url(os.environ['ATR_TEST_DATABASE_URL'])
        self.assertIn(url.host,('localhost','127.0.0.1'));self.assertEqual(url.port,65439)
        self.assertTrue(url.database.endswith('_test'))
        async def exercise():
            db=create_async_engine(url);schema='atr_exits_'+uuid4().hex
            try:
                async with db.begin() as c:await c.execute(text(f'CREATE SCHEMA "{schema}"'))
                scoped=db.execution_options(schema_translate_map={None:schema})
                async with scoped.begin() as c:await c.run_sync(Base.metadata.create_all)
                sessions=async_sessionmaker(scoped,expire_on_commit=False)
                async with sessions() as session:
                    session.add(RuntimeState(id=1,balance_usdt=1000,initial_balance_usdt=1000,
                        stake_usdt=30,default_leverage=25,max_open_trades=15,engine_mode='running',initialized=True))
                    await session.commit()
                async def tick(e,w,price,s):
                    self.record_tick(e,w,price,s)
                    return await e.process_market_update(s,price,[w],(),[w],event_source='ticker')
                async def read(signal):
                    async with sessions() as session:
                        return repository._trade_dict(await session.scalar(select(VirtualTrade).where(VirtualTrade.signal_id==signal)))
                with patch.object(repository,'async_session',sessions):
                    for i,s in enumerate(REFERENCE_PAIRS):
                        Clock.fixed=T0;side='buy' if i%2 else 'sell'
                        e,w,g,_=self.engine(s,1.8561794398258753,side,repo=repository)
                        await tick(e,w,99.9 if side=='sell' else 100.1,s)
                        async with sessions() as session:
                            state=deepcopy((await session.get(PairStrategyConfig,s)).strategy_state)
                        sc=next(iter(state['false_breakout']['scenarios'].values()))
                        self.assertNotIn('experiment_id',sc)
                        self.assertEqual(sc['exit_policy']['symbol'],s)
                        await tick(e,w,sc['point_1'],s);await tick(e,w,sc['point_2'],s)
                        p,=e.trade_manager.get_pending_trades();saved=await read(p['signal_id'])
                        self.assertEqual(saved['status'],'pending');self.assert_levels(saved,g,sc['point_1'])
                        async with sessions() as session:
                            state=deepcopy((await session.get(PairStrategyConfig,s)).strategy_state)
                        r,w2,_,_=self.engine(s,4,side,repo=repository,state={s:state})
                        r.trade_manager.restore_state([saved],1000,{s:sc['point_2']})
                        await tick(r,w2,sc['point_2'],s)
                        fill=sc['point_1']+(.03 if side=='buy' else -.03)
                        await tick(r,w2,fill,s)
                        opened=await read(p['signal_id']);self.assertEqual(opened['status'],'open')
                        self.assert_levels(opened,g,fill)
                        r.trade_manager.restore_state([opened],r.trade_manager.balance_usdt,{s:fill})
                        await tick(r,w2,opened['take_profit'],s)
                        closed=await read(p['signal_id']);self.assertEqual(closed['status'],'closed')
                        self.assertEqual(closed['strategy_metadata']['scenario']['exit_policy'],sc['exit_policy'])
                        self.assertNotIn('experiment_id',closed['strategy_metadata'])
                        await repository.save_trades([{'signal_id':p['signal_id'],'strategy_metadata':None}],r.trade_manager.balance_usdt)
                        self.assertEqual((await read(p['signal_id']))['strategy_metadata'],closed['strategy_metadata'])
                        legacy={**closed,'signal_id':'legacy-'+s,'strategy_metadata':None}
                        await repository.save_trades([legacy],r.trade_manager.balance_usdt)
                        self.assertIsNone((await read('legacy-'+s))['strategy_metadata'])
                async with scoped.connect() as c:
                    self.assertEqual(await c.scalar(select(func.count()).select_from(VirtualTrade)),30)
                print('ATR exits PostgreSQL evidence schema:',schema)
            finally:await db.dispose()
        asyncio.run(exercise())


if __name__=='__main__':unittest.main(verbosity=2)

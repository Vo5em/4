"""Balanced production execution, immutable policies and local SQL round trips."""
from copy import deepcopy
import csv,json
from datetime import timedelta,timezone
from decimal import Decimal
from pathlib import Path
from unittest.mock import patch
import unittest

from tests.test_atr_geometry import ATRHarness,Clock,T0,REFERENCE_PAIRS,repository
from tests.test_false_breakout_level_snapshot import LocalSession,run_immediate
from script.atr_exits import (CONFIG,BALANCED,LEGACY,freeze_exit_policy,policy_levels,
    validate_policy_risk,BalancedExitError,admission_rejection,scenario_policy)
from script.trade_manager import TradeManager

ROOT=Path(__file__).resolve().parents[1]
SHIPPED=json.loads((ROOT/'script/false_breakout_atr_exits.json').read_text())

class BalancedHarness(ATRHarness):
    def setUp(self):
        super().setUp()
        p=patch.dict(CONFIG,deepcopy(SHIPPED),clear=True);p.start();self.addCleanup(p.stop)
    def geometry(self,symbol='BTCUSDT',scale=1):
        # Common 25 bps ATR: all 13 exits cover fees without exceeding risk.
        return super().geometry(symbol,scale*25/REFERENCE_PAIRS[symbol]['reference_atr_bps'])
    def opened(self,symbol='BTCUSDT',side='sell'):
        Clock.fixed=T0;e,w,g,_=self.engine(symbol,side=side);p,sc=self.pending(e,w)
        self.tick(e,w,sc['point_1']);self.assertEqual(p['status'],'open')
        return e,w,g,p,sc

class BalancedTests(BalancedHarness):
    def test_exact_CSV_all15_and_disabled_pairs(self):
        rows=list(csv.DictReader((ROOT/'research/quarter_recovery_2026-12-14/balanced_parameters.csv').open(encoding='utf-8-sig')))
        for r in rows:
            if r['status']=='RESEARCH_CANDIDATE':self.assertEqual(CONFIG['pairs'][r['symbol']],[r['k_tp'],r['k_sl']])
            else:self.assertEqual(admission_rejection(r['symbol'],None),'BALANCED_PAIR_DISABLED')
        self.assertEqual(len(CONFIG['pairs']),13);self.assertEqual(CONFIG['mode'],BALANCED)
        self.assertEqual(admission_rejection('UNKNOWNUSDT',None),'BALANCED_UNKNOWN_PAIR')
        self.assertEqual(admission_rejection('BTCUSDT',None),'BALANCED_ATR_REQUIRED')

    def test_disabled_pair_never_creates_scenario_or_pending(self):
        for s in ['ADAUSDT','DOTUSDT']:
            e,w,_,_=self.engine(s);self.tick(e,w,99.9)
            self.assertFalse(e.export_strategy_states(s)['false_breakout']['scenarios'])
            self.assertFalse(e.trade_manager.trades)
            self.assertIn(s,e.pair_settings)  # still subscribed as a market pair
            with self.assertRaisesRegex(BalancedExitError,'BALANCED_PAIR_DISABLED'):freeze_exit_policy(self.geometry(s))

    def test_all13_both_sides_frozen_scenario_pending_actual_entry(self):
        for s in CONFIG['pairs']:
            for side in ['sell','buy']:
                with self.subTest(symbol=s,side=side):
                    e,w,g,p,sc=self.opened(s,side);policy=p['strategy_metadata']['scenario']['exit_policy']
                    self.assertEqual(policy['strategy_revision'],BALANCED);self.assertEqual(policy['schema_version'],2)
                    self.assertEqual(p['strategy_metadata']['exit_strategy_version'],BALANCED)
                    self.assertEqual(policy['atr_price'],str(g.atr_price));self.assertIsNone(policy['max_holding_seconds'])
                    levels=policy_levels(policy,side=p['side'],entry_price=p['entry_fill_price'],tick_size=p['tick_size'])
                    self.assertEqual(p['take_profit'],float(levels['take_profit']));self.assertEqual(p['stop_loss'],float(levels['stop_loss']))
                    self.assertEqual((p['stake_usdt'],p['leverage'],p['position_notional_usdt']),(30,25,750))
                    self.assertEqual((p['applied_fee_rate'],p['entry_fee_usdt']),(.00036,.27))

    def test_cap_inside_tick_and_LONG_SHORT(self):
        p=freeze_exit_policy(self.geometry())
        # Large frozen ATR forces clipping; awkward tick would otherwise overshoot.
        p={**p,'atr_price':'10','k_tp':'3','k_sl':'.1'}
        for side in ['long','short']:
            levels=policy_levels(p,side=side,entry_price='100.003',tick_size='.07')
            tp,sl,e=levels['take_profit'],levels['stop_loss'],levels['entry_price']
            self.assertLessEqual(abs(tp-e)/e*10000,150);self.assertEqual(tp%Decimal('.07'),0)
            self.assertTrue(sl<e<tp if side=='long' else tp<e<sl)
        with self.assertRaises(BalancedExitError):policy_levels(p,side='long',entry_price='1',tick_size='1')

    def test_fee_and_risk_rejection_no_coefficient_changes(self):
        p=freeze_exit_policy(self.geometry());before=deepcopy(p)
        for side,tp,sl,reason in [('long','100.01','99','FEES'),('short','99.99','101','FEES'),('long','101','95','GT30'),('short','99','105','GT30')]:
            with self.assertRaisesRegex(BalancedExitError,reason):validate_policy_risk(p,{'entry_price':100,'take_profit':tp,'stop_loss':sl},side=side,notional=750,fee_rate=.00036)
        self.assertEqual(p,before)
        with self.assertRaisesRegex(BalancedExitError,'FEES'):
            validate_policy_risk(p,{'entry_price':100,'take_profit':'100.05','stop_loss':99},side='long',notional=750,fee_rate=0)

    def test_pending_actual_gap_risk_rechecked_before_fee(self):
        e,w,g,_=self.engine();p,sc=self.pending(e,w);balance=e.trade_manager.balance_usdt
        e.trade_manager.on_price('BTCUSDT',10)
        self.assertEqual(p['status'],'cancelled');self.assertEqual(p['close_reason'],'BALANCED_SL_RISK_GT30')
        self.assertEqual(e.trade_manager.balance_usdt,balance);self.assertEqual(p['entry_fee_usdt'],0)

    def test_creation_rejects_risk_not_just_pending_activation(self):
        e,w,g,_=self.engine();p,sc=self.pending(e,w);data=deepcopy(p);data.update(signal_id='new-risk-plan',entry_mode='market',position_notional_usdt=750)
        # Runtime notional comes from stake*leverage, not signal-supplied accounting.
        data.update(wall_id='new-risk-wall',wall_price=101)
        self.assertIsNone(e.trade_manager.create_trade(data,e.pair_settings['BTCUSDT'],stake_usdt=10000))
        self.assertEqual(e.trade_manager.last_create_rejection_reason,'BALANCED_SL_RISK_GT30')

    def test_no_TIME30_or_TIME45_even_after_restart_and_mode_switch(self):
        e,w,g,p,sc=self.opened();saved=deepcopy(p);snapshot=deepcopy(p['strategy_metadata'])
        with patch.dict(CONFIG,{'mode':LEGACY}):
            manager=TradeManager(e.trading_settings);manager.restore_state([saved],e.trade_manager.balance_usdt)
            for sec in [1800,2700,86400]:
                Clock.fixed=p['opened_at']+timedelta(seconds=sec)
                self.assertEqual(manager.on_price('BTCUSDT',p['entry_fill_price']),[])
                self.assertEqual(saved['status'],'open')
            self.assertEqual(manager.trades[0]['strategy_metadata']['scenario'],snapshot['scenario'])
            self.assertIsNone(manager._holding_deadline(manager.trades[0]))
            event,=manager.on_price('BTCUSDT',p['take_profit']);self.assertEqual(event['trade']['close_reason'],'TAKE_PROFIT')

    def test_legacy_time30_OPEN_and_PENDING_keep_saved_policy(self):
        for opened in [False,True]:
            Clock.fixed=T0
            with patch.dict(CONFIG,{'mode':LEGACY}):
                e,w,g,_=self.engine();p,sc=self.pending(e,w)
                if opened:self.tick(e,w,sc['point_1'])
            original=deepcopy(p['strategy_metadata']['scenario']['exit_policy']);saved=deepcopy(p)
            manager=TradeManager(e.trading_settings);manager.restore_state([saved],e.trade_manager.balance_usdt,{'BTCUSDT':sc['point_2']})
            if not opened:manager.on_price('BTCUSDT',sc['point_2']);manager.on_price('BTCUSDT',sc['point_1'])
            restored=manager.trades[0];self.assertEqual(restored['status'],'open')
            self.assertEqual(restored['strategy_metadata']['scenario']['exit_policy'],original)
            Clock.fixed=restored['opened_at']+timedelta(seconds=1800)
            event,=manager.on_price('BTCUSDT',restored['entry_fill_price']);self.assertEqual(event['trade']['close_reason'],'TIME30')

    def test_TP_SL_both_sides_and_no_double_close_fees(self):
        for side in ['buy','sell']:
            for field,reason in [('take_profit','TAKE_PROFIT'),('stop_loss','STOP_LOSS')]:
                e,w,g,p,sc=self.opened(side=side);price=p[field]
                event,=e.trade_manager.on_price('BTCUSDT',price);self.assertEqual(p['close_reason'],reason)
                gross=750*(price/p['entry_fill_price']-1)*(1 if side=='buy' else -1)
                net=gross-.27-750*price/p['entry_fill_price']*.00036
                self.assertAlmostEqual(p['profit_usdt'],net);self.assertAlmostEqual(e.trade_manager.balance_usdt,1000+net)
                self.assertEqual(e.trade_manager.on_price('BTCUSDT',price),[])
                self.assertAlmostEqual(e.trade_manager.balance_usdt,1000+net)

    def test_second_OPEN_blocked_and_snapshot_not_live_CONFIG(self):
        e,w,g,p,sc=self.opened();old=deepcopy(p)
        data=deepcopy(p);data.update(signal_id='another',entry_mode='market',wall_id='another-wall',wall_price=101)
        self.assertIsNone(e.trade_manager.create_trade(data,e.pair_settings['BTCUSDT']))
        self.assertIn('OPEN',e.trade_manager.last_create_rejection_reason)
        with patch.dict(CONFIG,{'pairs':{'BTCUSDT':['99','99']},'mode':LEGACY}):
            policy=scenario_policy(sc,g);levels=policy_levels(policy,side=p['side'],entry_price=p['entry_fill_price'],tick_size=p['tick_size'])
            self.assertEqual(float(levels['take_profit']),old['take_profit'])

    def test_pre_entry_quote_cannot_close_a_Balanced_position(self):
        e,w,g,p,sc=self.opened();Clock.fixed+=timedelta(seconds=1)
        self.assertEqual(e.trade_manager.on_price('BTCUSDT',p['stop_loss'],price_at=p['opened_at']-timedelta(seconds=1)),[])
        self.assertEqual(p['status'],'open')

    def test_Balanced_P1_budget_600_is_not_a_holding_timeout(self):
        e,w,g,_=self.engine();p,sc=self.pending(e,w)
        Clock.fixed=T0+timedelta(seconds=601)
        e.trade_manager.on_price('BTCUSDT',sc['point_1'])
        self.assertEqual(p['status'],'cancelled');self.assertEqual(p['close_reason'],'P1_TO_ENTRY_TIMEOUT')
        self.assertEqual(p['entry_fee_usdt'],0)

    def test_disabled_legacy_PENDING_cannot_enter_but_OPEN_is_preserved(self):
        for opened in [False,True]:
            Clock.fixed=T0
            with patch.dict(CONFIG,{'mode':LEGACY}):
                e,w,g,_=self.engine('ADAUSDT');p,sc=self.pending(e,w)
                if opened:self.tick(e,w,sc['point_1'])
            before=deepcopy(p)
            if not opened:
                e.trade_manager.on_price('ADAUSDT',sc['point_1'])
                self.assertEqual(p['close_reason'],'BALANCED_PAIR_DISABLED')
            else:
                self.assertEqual(e.trade_manager.on_price('ADAUSDT',p['entry_fill_price']),[])
                self.assertEqual(p['take_profit'],before['take_profit']);self.assertEqual(p['stop_loss'],before['stop_loss']);self.assertEqual(p['status'],'open')

    def test_local_SQL_pending_restart_OPEN_CLOSED_metadata(self):
        from sqlalchemy import create_engine
        from sqlalchemy.orm import Session
        from sqlalchemy import select
        from database.models import VirtualTrade,PairStrategyConfig
        from database.models import Base
        db=create_engine('sqlite:///:memory:');Base.metadata.create_all(db)
        self.addCleanup(db.dispose)
        with patch.object(repository,'async_session',lambda:LocalSession(db)):
            e,w,g,_=self.engine(repo=repository);p,sc=self.pending(e,w)
            def read():
                with Session(db) as session:return repository._trade_dict(session.scalar(select(VirtualTrade).where(VirtualTrade.signal_id==p['signal_id'])))
            saved=read();self.assertEqual(saved['strategy_metadata']['exit_strategy_version'],BALANCED)
            state=e.export_strategy_states('BTCUSDT');r,w2,_,_=self.engine(scale=2,state={'BTCUSDT':state},repo=repository)
            r.trade_manager.restore_state([saved],1000,{'BTCUSDT':sc['point_2']})
            self.tick(r,w2,sc['point_2']);self.tick(r,w2,sc['point_1']);opened=read();self.assertEqual(opened['status'],'open')
            r.trade_manager.restore_state([opened],r.trade_manager.balance_usdt)
            Clock.fixed=opened['opened_at'].replace(tzinfo=timezone.utc)+timedelta(seconds=2800);self.tick(r,w2,opened['entry_fill_price']);self.assertEqual(read()['status'],'open')
            Clock.fixed+=timedelta(seconds=1)
            self.tick(r,w2,opened['stop_loss']);closed=read();self.assertEqual(closed['close_reason'],'STOP_LOSS')
            self.assertEqual(closed['strategy_metadata']['scenario']['exit_policy'],sc['exit_policy'])
            self.assertEqual(closed['strategy_metadata']['exit_strategy_version'],BALANCED)
            run_immediate(repository.save_trades([{'signal_id':p['signal_id'],'strategy_metadata':None}],r.trade_manager.balance_usdt))
            self.assertEqual(read()['strategy_metadata']['scenario']['exit_policy'],sc['exit_policy'])

if __name__=='__main__':unittest.main(verbosity=2)

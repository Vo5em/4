"""Model B: causal ATR, all15 references, real Scanner/Engine/repository paths.

No network, application startup or production database. SQLite round trips use
the production repository and discard all temporary tables with their engine.
"""
import asyncio
from copy import deepcopy
from dataclasses import replace, FrozenInstanceError
from datetime import datetime, timedelta, timezone
from decimal import Decimal
import json
import os
from time import monotonic
import unittest
from unittest.mock import patch, AsyncMock

os.environ.setdefault('DATABASE_URL','postgresql+asyncpg://127.0.0.1/crypto_bot_test')
from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session
from database import request as repository
from database.models import VirtualTrade, PairStrategyConfig, RuntimeState, MarketPrice
from script.atr_geometry import (REFERENCE_PAIRS, PARAMETERS, ATRGeometry, ATRGeometryError,
                                 geometry_from_candles, validate_frozen_trade)
from script.settings import PairSettings, TradingSettings
from script.engine import TradingEngine, MARKET_PRICE_SOURCE
from script.strategies import FalseBreakoutStrategy, StrategyContext
from script.trade_levels import calculate_false_breakout_points, calculate_levels_from_entry
from script.atr_exits import policy_levels, policy_bps
from script.market_data import analyze_synced_orderbook
from script.orderbook import LocalOrderBook
from script.wall_tracker import WallTracker
from script.trade_flow import TradeFlow
from script import historical_levels
from tests.test_false_breakout_level_snapshot import LocalSession, run_immediate

T0=datetime(2026,12,7,10,0,30,tzinfo=timezone.utc)
class Clock(datetime):
    fixed=T0
    @classmethod
    def now(cls,tz=None):return cls.fromtimestamp(cls.fixed.timestamp(),tz or timezone.utc)

def pair(symbol='BTCUSDT'):
    return PairSettings(symbol,**REFERENCE_PAIRS[symbol]['original'],
        false_breakout_observation_timeout_seconds=1800,min_wall_ratio=2,
        min_wall_notional_usdt=100,min_wall_age_seconds=40)

def candles(symbol='BTCUSDT',scale=1,now=T0,price=100):
    end=now.replace(minute=now.minute//5*5,second=0,microsecond=0)
    width=price*REFERENCE_PAIRS[symbol]['reference_atr_bps']*scale/10000
    return [{'start_time':end-timedelta(minutes=5*(300-i)),
             'open':price,'high':price+width/2,'low':price-width/2,'close':price,'volume':1}
            for i in range(300)]

class ATRHarness(unittest.TestCase):
    def setUp(self):
        Clock.fixed=T0
        # Existing lifecycle/geometry regressions explicitly exercise legacy;
        # Balanced has its own integration harness with the shipped policy.
        from script.atr_exits import CONFIG
        legacy = deepcopy(CONFIG.get('legacy_time30', CONFIG))
        legacy['mode'] = 'legacy_time30'
        policy_patch = patch.dict(CONFIG, legacy, clear=True)
        policy_patch.start();self.addCleanup(policy_patch.stop)
        for module in ['script.engine','script.strategies','script.trade_manager','script.market_data','script.historical_levels']:
            p=patch(module+'.datetime',Clock);p.start();self.addCleanup(p.stop)
        p=patch('script.strategies.record_scenario_event');p.start();self.addCleanup(p.stop)

    def geometry(self,symbol='BTCUSDT',scale=1):
        return geometry_from_candles(symbol,candles(symbol,scale,Clock.fixed),now=Clock.fixed)

    def engine(self,symbol='BTCUSDT',scale=1,side='sell',repo=None,state=None):
        e=TradingEngine({symbol:pair(symbol)},TradingSettings(stake_usdt=30,leverage=25,max_open_trades=15),
            enabled_strategies={symbol:{'false_breakout'}},repository=repo,strategy_states=state)
        e.instrument_tick_sizes[symbol]=.00001
        g=self.geometry(symbol,scale);level=self.publish(e,symbol,g,side)
        wall={'side':side,'price':100.,'first_seen_at':'atr-test-'+symbol+'-'+side,
              'current_size':100000.,'wall_ratio':900.,'age':60.,'atr_geometry_id':g.snapshot_id}
        e.start();return e,wall,g,level

    def publish(self,e,symbol,g,side):
        level={'price':100.,'type':'RESISTANCE' if side=='sell' else 'SUPPORT',
               'touch_count':3,'timeframe':'5m','phase_origin_known':True,
               'current_phase_side':'below' if side=='sell' else 'above',
               'current_phase_touch_count':3,'confirmed_transitions':[],
               'current_phase_calculated_at':Clock.fixed.isoformat(),
               'atr_geometry_id':g.snapshot_id}
        e.set_historical_levels(symbol,(level,),applied_settings={
            'historical_level_refresh_seconds':300,'atr_geometry':g.as_metadata()})
        return level

    def record_tick(self,e,wall,price,symbol=None):
        symbol=symbol or next(iter(e.pair_settings));now=Clock.now(timezone.utc);stamp=int(now.timestamp()*1000);tick=monotonic()
        e.record_orderbook_market_data(symbol,message_time_ms=stamp,cts_ms=stamp,sequence=stamp,update_id=stamp,
            received_monotonic=tick,received_at=now,delivery_lag_ms=0,synchronized=True,generation=1)
        e.record_price_market_data(symbol,event_time_ms=stamp,message_time_ms=stamp,sequence=stamp,trade_id=str(stamp),
            received_monotonic=tick,received_at=now,delivery_lag_ms=0,price_value=price,source=MARKET_PRICE_SOURCE,
            connection_generation=1,value_updated_at_ms=stamp,value_updated_monotonic=tick)
        return symbol

    def tick(self,e,wall,price,symbol=None):
        symbol=self.record_tick(e,wall,price,symbol)
        return run_immediate(e.process_market_update(symbol,price,[wall],(),[wall],event_source='ticker'))

    def pending(self,e,wall,symbol=None):
        symbol=symbol or next(iter(e.pair_settings));side=wall['side']
        self.tick(e,wall,99.9 if side=='sell' else 100.1,symbol)
        scenario,=e.export_strategy_states(symbol)['false_breakout']['scenarios'].values()
        Clock.fixed+=timedelta(seconds=1);self.tick(e,wall,scenario['point_1'],symbol)
        Clock.fixed+=timedelta(seconds=1);self.tick(e,wall,scenario['point_2'],symbol)
        pending,=e.trade_manager.get_pending_trades();return pending,scenario

class ATRUnitTests(ATRHarness):
    def test_all15_half_equal_double_and_proportions(self):
        self.assertEqual(len(REFERENCE_PAIRS),15);self.assertEqual(len(PARAMETERS),10)
        for s in REFERENCE_PAIRS:
            base=pair(s);original=REFERENCE_PAIRS[s]['original']
            for scale in [.5,1,2,4]:  #4 explicitly proves absence of model-C clipping.
                with self.subTest(symbol=s,scale=scale):
                    g=self.geometry(s,scale);settings=g.settings(base)
                    self.assertAlmostEqual(g.scale,scale,places=10)
                    for name,v in original.items():self.assertAlmostEqual(getattr(settings,name),v*scale,places=9)
                    self.assertAlmostEqual(settings.false_breakout_point_1_offset_bps/settings.false_breakout_point_2_distance_bps,
                        original['false_breakout_point_1_offset_bps']/original['false_breakout_point_2_distance_bps'])
                    for name in ['min_wall_ratio','min_wall_notional_usdt','min_wall_age_seconds','consumed_ratio','leverage','maker_fee_rate','taker_fee_rate','max_open_trades','false_breakout_observation_timeout_seconds','false_breakout_v2_share_bps','false_breakout_v3_adaptive_share_bps']:
                        self.assertEqual(getattr(settings,name),getattr(base,name))

    def test_RMA_manual_seed_and_recurrence(self):
        data=candles();width=data[0]['high']-data[0]['low'];data[-1]['high']+=1
        g=geometry_from_candles('BTCUSDT',data,now=T0)
        self.assertAlmostEqual(g.atr_price,width+1/14)

    def test_no_future_candles_or_price_denominator(self):
        data=candles();g=geometry_from_candles('BTCUSDT',data,now=T0)
        data.append({'start_time':T0.replace(second=0),'open':100.,'high':1e9,'low':1e-9,'close':1e8})
        self.assertEqual(geometry_from_candles('BTCUSDT',data,now=T0),g)
        with self.assertRaises(ATRGeometryError):g.require_current(T0,event_at=T0-timedelta(minutes=1))
        with self.assertRaises(ATRGeometryError):g.require_current(T0+timedelta(minutes=5))

    def test_missing_corrupt_zero_and_extreme_ATR_fail_closed(self):
        for mutation in ['short','gap','duplicate','nan','badOHLC','zero','extreme']:
            data=candles()
            if mutation=='short':data=data[-14:]
            elif mutation=='gap':data.pop(-10)
            elif mutation=='duplicate':data.insert(10,data[10])
            elif mutation=='nan':data[-1]['high']=float('nan')
            elif mutation=='badOHLC':data[-1]['low']=101
            elif mutation=='zero':
                for c in data:c.update(high=100.,low=100.)
            else:
                for c in data:c.update(high=1e6,low=1e-5)
            with self.subTest(mutation=mutation),self.assertRaises((ATRGeometryError,ValueError)):
                geometry_from_candles('BTCUSDT',data,now=T0)
        with self.assertRaises(ATRGeometryError):geometry_from_candles('ETHUSDT',candles(),now=T0)

    def test_snapshot_immutable_serialized_and_independent_of_live_settings(self):
        g=self.geometry();restored=ATRGeometry.from_metadata(json.loads(json.dumps(g.as_metadata())))
        self.assertEqual(g,restored)
        with self.assertRaises(FrozenInstanceError):restored.scale=3
        external=g.as_metadata();external['applied_parameters']['max_wall_distance_bps']=42
        self.assertNotEqual(external['applied_parameters'],g.as_metadata()['applied_parameters'])
        with self.assertRaises(ATRGeometryError):ATRGeometry.from_metadata(external)
        self.assertEqual(g.settings(replace(pair(),false_breakout_stop_loss_bps=999)).false_breakout_stop_loss_bps,
                         g.settings(pair()).false_breakout_stop_loss_bps)

    def test_coarse_ADA_tick_rounding_both_sides_and_exit_anchors(self):
        for scale in [.01,.5,1,1.1354294446853181,2,4]:
            g=self.geometry('ADAUSDT',scale);p=g.settings(pair('ADAUSDT'))
            for side in ['buy','sell']:
                x,y=calculate_false_breakout_points(wall_side=side,wall_price=.1276,tick_size=.0001,
                    point_1_offset_bps=p.false_breakout_point_1_offset_bps,point_2_distance_bps=p.false_breakout_point_2_distance_bps)
                if side=='buy':self.assertLess(y,x);self.assertLess(x,Decimal('.1276'))
                else:self.assertGreater(y,x);self.assertGreater(x,Decimal('.1276'))
                levels=calculate_levels_from_entry(side='long' if side=='buy' else 'short',entry_price=.1277,tick_size=.0001,
                    take_profit_bps=p.false_breakout_take_profit_bps,stop_loss_bps=p.false_breakout_stop_loss_bps)
                for value in [x,y,levels['take_profit'],levels['stop_loss']]:self.assertEqual(value%Decimal('.0001'),0)

    def test_historical_adapter_all15_scales_cluster_phase_and_touch(self):
        async def local_cpu(function,*args,**kwargs):
            return function(*args,**kwargs)
        for s in REFERENCE_PAIRS:
            for scale in [.5,1,2]:
                # The OS sandbox blocks event-loop socketpair creation. IO is
                # mocked and the real CPU adapter runs synchronously here.
                with self.subTest(symbol=s,scale=scale),patch.object(historical_levels.asyncio,'to_thread',local_cpu),patch.object(historical_levels,'fetch_closed_bybit_candles',AsyncMock(return_value=candles(s,scale))),patch.object(historical_levels,'calculate_horizontal_levels',return_value=({'price':100.,'type':'SUPPORT','touch_count':3,'timeframe':'5m'},)) as cluster,patch.object(historical_levels,'analyze_level_phase',wraps=historical_levels.analyze_level_phase) as phase:
                    result=run_immediate(historical_levels.fetch_historical_level_snapshot(s,pair(s),atr_enabled=True))
                    geometry=ATRGeometry.from_metadata(result['atr_geometry']);settings=geometry.settings(pair(s))
                    self.assertAlmostEqual(cluster.call_args.kwargs['pctbound'],settings.historical_level_pctbound)
                    self.assertAlmostEqual(phase.call_args.kwargs['touch_zone_bps'],settings.historical_level_touch_zone_bps)
                    self.assertAlmostEqual(phase.call_args.kwargs['touch_reset_bps'],settings.historical_level_touch_reset_bps)
                    self.assertAlmostEqual(phase.call_args.kwargs['break_confirm_bps'],settings.historical_level_break_confirm_bps)
                    self.assertEqual(result['levels'][0]['atr_geometry_id'],geometry.snapshot_id)

    def test_real_Scanner_WallTracker_all15_use_same_geometry(self):
        for s in REFERENCE_PAIRS:
            for scale in [.5,1,2]:
                g=self.geometry(s,scale);settings=g.settings(pair(s));radius=settings.max_wall_distance_bps
                book=LocalOrderBook();inside=100*(1+radius*.8/10000);outside=100*(1+radius*1.1/10000)
                book.load_snapshot({'u':1,'seq':1,'b':[[99.999,1]],'a':[[inside,10000],[100.0001,1],[100.0002,1],[outside,10000]]})
                tracker=WallTracker(min_age_seconds=40)
                flow=TradeFlow().get_flow()
                def scan():return analyze_synced_orderbook(book,100.,flow,pair(s),tracker,atr_required=True,atr_geometry=g)
                with self.subTest(symbol=s,scale=scale),patch('script.wall_tracker.time.monotonic',return_value=1):first=scan()
                self.assertIn(inside,[r['price'] for r in first['nearby_levels']]);self.assertNotIn(outside,[r['price'] for r in first['nearby_levels']])
                with patch('script.wall_tracker.time.monotonic',return_value=42):stable=scan()
                self.assertTrue(stable['stable_walls']);self.assertTrue(all(w['atr_geometry_id']==g.snapshot_id for w in stable['stable_walls']))
                self.assertAlmostEqual(stable['applied_scanner_distance_bps'],radius)

class ATREngineTests(ATRHarness):
    def test_SQL_8decimal_projection_restores_exact_frozen_bps_only(self):
        e,wall,g,_=self.engine(scale=1.8561794398258753);pending,sc=self.pending(e,wall)
        projected=deepcopy(pending)
        for key in ['take_profit_bps','stop_loss_bps']:
            projected[key]=float(Decimal(str(projected[key])).quantize(Decimal('.00000001')))
        e.trade_manager.restore_state([projected],1000)
        restored,=e.trade_manager.trades
        self.assertEqual(restored['take_profit_bps'],pending['take_profit_bps'])
        self.assertEqual(restored['stop_loss_bps'],pending['stop_loss_bps'])
        bad=deepcopy(projected);bad['take_profit_bps']+=1
        e.trade_manager.restore_state([bad],1000)
        with self.assertRaises(ATRGeometryError):validate_frozen_trade(e.trade_manager.trades[0])

    def test_wall_level_matching_uses_scaled_distance_not_fixed13(self):
        for scale,admitted in [(.5,False),(1,False),(2,True)]:
            Clock.fixed=T0;e,wall,g,level=self.engine(scale=scale)
            e.set_historical_levels('BTCUSDT',({**level,'price':100.2},),
                applied_settings={'atr_geometry':g.as_metadata()})
            self.tick(e,wall,99.9)
            scenarios=e.export_strategy_states('BTCUSDT')['false_breakout']['scenarios']
            self.assertEqual(bool(scenarios),admitted)

    def test_observing_restart_keeps_original_points_and_scale(self):
        e,wall,g,_=self.engine(scale=2);self.tick(e,wall,99.9)
        state=json.loads(json.dumps(e.export_strategy_states('BTCUSDT')))
        original=deepcopy(next(iter(state['false_breakout']['scenarios'].values())))
        Clock.fixed+=timedelta(seconds=300)
        restored,wall2,changed,_=self.engine(scale=.5,state={'BTCUSDT':state})
        self.tick(restored,wall2,99.9);self.tick(restored,wall2,original['point_1']);self.tick(restored,wall2,original['point_2'])
        p,=restored.trade_manager.get_pending_trades()
        saved=p['strategy_metadata']['scenario']
        for k in ['point_1','point_2','atr_geometry','take_profit_bps','stop_loss_bps']:
            self.assertEqual(saved[k],original[k])

    def test_all15_real_Engine_admits_and_freezes_both_directions(self):
        for symbol in REFERENCE_PAIRS:
            for side in ['sell','buy']:
                Clock.fixed=T0;e,wall,g,level=self.engine(symbol,2,side)
                with self.subTest(symbol=symbol,side=side):
                    pending,scenario=self.pending(e,wall,symbol)
                    self.assertEqual(pending['strategy_metadata']['atr_geometry'],g.as_metadata())
                    policy=pending['strategy_metadata']['scenario']['exit_policy']
                    self.assertAlmostEqual(pending['take_profit_bps'],policy_bps(policy,pending['entry_price'])['take_profit_bps'])
                    self.assertEqual(pending['strategy_metadata']['scenario']['strategy_version'],'V1')
                    self.assertEqual(pending['stake_usdt'],30);self.assertEqual(pending['leverage'],25)
                    frozen=deepcopy(pending['strategy_metadata']['scenario']);Clock.fixed+=timedelta(seconds=300)
                    changed=self.geometry(symbol,4);self.publish(e,symbol,changed,side);wall={**wall,'atr_geometry_id':changed.snapshot_id}
                    self.tick(e,wall,frozen['point_2'],symbol);self.tick(e,wall,frozen['point_1'],symbol)
                    opened,=e.trade_manager.get_open_trades();self.assertEqual(opened['strategy_metadata']['atr_geometry'],g.as_metadata())
                    expected=policy_levels(policy,side=opened['side'],entry_price=opened['entry_fill_price'],tick_size=opened['tick_size'])
                    self.assertEqual(opened['take_profit'],float(expected['take_profit']));self.assertEqual(opened['stop_loss'],float(expected['stop_loss']))
                    self.tick(e,wall,opened['take_profit'],symbol);self.assertEqual(opened['status'],'closed')
                    self.assertEqual(opened['strategy_metadata']['scenario']['atr_geometry'],g.as_metadata())

    def test_missing_ATR_or_mixed_Scanner_level_generation_admits_nothing(self):
        e,wall,g,level=self.engine()
        e.set_historical_levels('BTCUSDT',(level,))
        self.tick(e,wall,99.9);self.assertFalse(e.export_strategy_states('BTCUSDT')['false_breakout']['scenarios'])
        self.publish(e,'BTCUSDT',g,'sell');wrong={**wall,'atr_geometry_id':'stale'}
        self.tick(e,wrong,99.9);self.assertFalse(e.export_strategy_states('BTCUSDT')['false_breakout']['scenarios'])
        e.set_historical_levels('BTCUSDT',({**level,'atr_geometry_id':'old'},),applied_settings={'atr_geometry':g.as_metadata()})
        self.tick(e,wall,99.9);self.assertFalse(e.export_strategy_states('BTCUSDT')['false_breakout']['scenarios'])

    def test_frozen_pending_not_overwritten_or_repriced_after_restart(self):
        e,wall,g,_=self.engine(scale=2);p,scenario=self.pending(e,wall)
        state=json.loads(json.dumps(e.export_strategy_states('BTCUSDT')));snapshot=deepcopy(p)
        Clock.fixed+=timedelta(seconds=300);restored,wall2,changed,_=self.engine(scale=.5,state={'BTCUSDT':state})
        restored.trade_manager.restore_state([deepcopy(snapshot)],e.trade_manager.balance_usdt,{'BTCUSDT':scenario['point_2']})
        self.tick(restored,wall2,scenario['point_2']);self.tick(restored,wall2,scenario['point_1'])
        opened,=restored.trade_manager.get_open_trades()
        self.assertEqual(opened['take_profit_bps'],p['take_profit_bps']);self.assertEqual(opened['stop_loss_bps'],p['stop_loss_bps'])
        self.assertEqual(opened['strategy_metadata']['atr_geometry'],g.as_metadata());self.assertNotEqual(changed.scale,g.scale)

    def test_corrupt_frozen_trade_rejected_not_silently_refilled(self):
        e,wall,g,_=self.engine();p,scenario=self.pending(e,wall);p['take_profit_bps']*=2
        with self.assertRaises(ATRGeometryError):validate_frozen_trade(p)
        eligible={p['signal_id']}
        e.trade_manager.on_price('BTCUSDT',scenario['point_2'],eligible_signal_ids=eligible)
        e.trade_manager.on_price('BTCUSDT',scenario['point_1'],eligible_signal_ids=eligible)
        self.assertFalse(e.trade_manager.get_open_trades())
        self.assertEqual(p['close_reason'],'INVALID_TRADE_LEVELS')

class ATRRepositoryTests(ATRHarness):
    def test_SQL_roundtrip_scenario_pending_open_closed_restart_and_NULL_legacy(self):
        db=create_engine('sqlite:///:memory:');self.addCleanup(db.dispose)
        for table in [VirtualTrade.__table__,PairStrategyConfig.__table__,RuntimeState.__table__,MarketPrice.__table__]:table.create(db)
        with patch.object(repository,'async_session',lambda:LocalSession(db)):
            e,wall,g,_=self.engine(repo=repository)
            self.tick(e,wall,99.9)
            with Session(db) as session:
                sc=session.get(PairStrategyConfig,'BTCUSDT').strategy_state['false_breakout']['scenarios'];self.assertEqual(next(iter(sc.values()))['atr_geometry'],g.as_metadata())
            scenario,=e.export_strategy_states('BTCUSDT')['false_breakout']['scenarios'].values()
            self.tick(e,wall,scenario['point_1']);self.tick(e,wall,scenario['point_2']);p,=e.trade_manager.get_pending_trades()
            def read():
                with Session(db) as session:return repository._trade_dict(session.scalar(select(VirtualTrade).where(VirtualTrade.signal_id==p['signal_id'])))
            saved=read();self.assertEqual(saved['status'],'pending');self.assertEqual(saved['strategy_metadata']['atr_geometry'],g.as_metadata())
            with Session(db) as session:state=deepcopy(session.get(PairStrategyConfig,'BTCUSDT').strategy_state)
            Clock.fixed+=timedelta(seconds=300);r,w,new,_=self.engine(scale=4,repo=repository,state={'BTCUSDT':state})
            r.trade_manager.restore_state([saved],e.trade_manager.balance_usdt,{'BTCUSDT':scenario['point_2']})
            self.tick(r,w,scenario['point_2']);self.tick(r,w,scenario['point_1']);opened=read()
            self.assertEqual(opened['status'],'open');self.assertEqual(opened['strategy_metadata']['atr_geometry'],g.as_metadata())
            self.tick(r,w,opened['take_profit']);closed=read();self.assertEqual(closed['status'],'closed');self.assertEqual(closed['strategy_metadata']['atr_geometry'],g.as_metadata())
            run_immediate(repository.save_trades([{**closed,'strategy_metadata':None}],r.trade_manager.balance_usdt))
            self.assertEqual(read()['strategy_metadata']['atr_geometry'],g.as_metadata())
            legacy={**closed,'signal_id':'legacy-row','strategy_metadata':None}
            run_immediate(repository.save_trades([legacy],r.trade_manager.balance_usdt))
            with Session(db) as session:self.assertIsNone(session.scalar(select(VirtualTrade).where(VirtualTrade.signal_id=='legacy-row')).strategy_metadata)

@unittest.skipUnless(os.getenv('ATR_TEST_DATABASE_URL'),'Set ATR_TEST_DATABASE_URL to dedicated localhost:65439 *_test PostgreSQL')
class ATRPostgreSQLTests(ATRHarness):
    def test_all15_real_Engine_PostgreSQL_JSON_restart_open_closed(self):
        from sqlalchemy import text
        from sqlalchemy.engine import make_url
        from sqlalchemy.ext.asyncio import create_async_engine,async_sessionmaker
        from database.models import Base
        from uuid import uuid4
        url=make_url(os.environ['ATR_TEST_DATABASE_URL'])
        self.assertIn(url.host,('127.0.0.1','localhost','::1'));self.assertEqual(url.port,65439)
        self.assertTrue(url.database.endswith('_test'));self.assertEqual(url.drivername,'postgresql+asyncpg')
        async def exercise():
            db=create_async_engine(url);schema='atr_b_'+uuid4().hex
            try:
                async with db.begin() as conn:await conn.execute(text(f'CREATE SCHEMA "{schema}"'))
                scoped=db.execution_options(schema_translate_map={None:schema})
                async with scoped.begin() as conn:await conn.run_sync(Base.metadata.create_all)
                sessions=async_sessionmaker(scoped,expire_on_commit=False)
                async with sessions() as session:
                    session.add(RuntimeState(id=1,balance_usdt=1000,initial_balance_usdt=1000,stake_usdt=30,
                        default_leverage=25,max_open_trades=15,engine_mode='running',initialized=True))
                    await session.commit()
                async def tick(e,w,price,s):
                    self.record_tick(e,w,price,s)
                    return await e.process_market_update(s,price,[w],(),[w],event_source='ticker')
                async def read(signal):
                    async with sessions() as session:
                        return repository._trade_dict(await session.scalar(select(VirtualTrade).where(VirtualTrade.signal_id==signal)))
                with patch.object(repository,'async_session',sessions):
                    for i,s in enumerate(REFERENCE_PAIRS):
                        with self.subTest(symbol=s):
                            Clock.fixed=T0;side='sell' if i%2 else 'buy';e,w,g,_=self.engine(s,1.8561794398258753,side,repo=repository)
                            await tick(e,w,99.9 if side=='sell' else 100.1,s)
                            async with sessions() as session:
                                state=deepcopy((await session.get(PairStrategyConfig,s)).strategy_state)
                            sc=next(iter(state['false_breakout']['scenarios'].values()))
                            self.assertEqual(sc['atr_geometry'],g.as_metadata())
                            await tick(e,w,sc['point_1'],s);await tick(e,w,sc['point_2'],s)
                            p,=e.trade_manager.get_pending_trades();saved=await read(p['signal_id'])
                            self.assertEqual(saved['status'],'pending');self.assertEqual(saved['strategy_metadata']['atr_geometry'],g.as_metadata())
                            async with sessions() as session:
                                state=deepcopy((await session.get(PairStrategyConfig,s)).strategy_state)
                            Clock.fixed+=timedelta(seconds=300)
                            r,w2,new,_=self.engine(s,4,side,repo=repository,state={s:state})
                            r.trade_manager.restore_state([saved],1000,{s:sc['point_2']})
                            await tick(r,w2,sc['point_2'],s);await tick(r,w2,sc['point_1'],s)
                            opened=await read(p['signal_id']);self.assertEqual(opened['status'],'open')
                            self.assertEqual(opened['strategy_metadata']['atr_geometry'],g.as_metadata())
                            await tick(r,w2,opened['take_profit'],s);closed=await read(p['signal_id'])
                            self.assertEqual(closed['status'],'closed');self.assertEqual(closed['strategy_metadata']['atr_geometry'],g.as_metadata())
                            policy=closed['strategy_metadata']['scenario']['exit_policy']
                            self.assertAlmostEqual(closed['take_profit_bps'],policy_bps(policy,closed['entry_fill_price'])['take_profit_bps'])
                async with scoped.connect() as conn:
                    self.assertEqual(await conn.scalar(select(__import__('sqlalchemy').func.count()).select_from(VirtualTrade)),15)
                print('ATR PostgreSQL evidence schema:',schema)
            finally:await db.dispose()
        asyncio.run(exercise())

if __name__=='__main__':unittest.main(verbosity=2)

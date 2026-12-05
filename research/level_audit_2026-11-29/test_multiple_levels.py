"""Synthetic two-level audit of unchanged production strategy and execution."""
import asyncio,json,logging,sys,unittest
from pathlib import Path
from unittest.mock import patch

ROOT=Path(__file__).resolve().parents[2]
sys.path.insert(0,str(ROOT))
from script.engine import TradingEngine
from script.settings import PairSettings,TradingSettings
from tests.level_snapshot_engine_fixture import market_tick

OUT=Path(__file__).resolve().parent
RESULTS=[]


def setup(side,tp=1000):
    pair=PairSettings('ETHUSDT',max_wall_distance_bps=1000,max_wall_level_distance_bps=13,
        false_breakout_point_1_offset_bps=3,false_breakout_point_2_distance_bps=3,
        false_breakout_observation_timeout_seconds=600,
        false_breakout_take_profit_bps=tp,false_breakout_stop_loss_bps=1000)
    engine=TradingEngine({'ETHUSDT':pair},TradingSettings(max_open_trades=15),
                         enabled_strategies={'ETHUSDT':{'false_breakout'}})
    engine.instrument_tick_sizes['ETHUSDT']=.01
    prices=(100.,99.) if side=='buy' else (100.,101.)
    walls=[{'side':side,'price':p,'current_size':100000.,'wall_ratio':100.,'age':60.,
            'first_seen_at':'synthetic-'+str(p)} for p in prices]
    levels=[{'price':p,'type':'SUPPORT' if side=='buy' else 'RESISTANCE','touch_count':3,
             'timeframe':'5m','phase_origin_known':True,
             'current_phase_side':'above' if side=='buy' else 'below',
             'current_phase_touch_count':2,'confirmed_transitions':[]} for p in prices]
    engine.set_historical_levels('ETHUSDT',tuple(levels));engine.start()
    return engine,walls


async def tick(engine,walls,price):
    # Use the real feed-metadata recording helper, then pass all walls to
    # production reconciliation; no entry/exit methods are mocked.
    from datetime import datetime,timezone
    from time import monotonic
    from script.engine import MARKET_PRICE_SOURCE
    now=datetime.now(timezone.utc);stamp=int(now.timestamp()*1000);clock=monotonic()
    engine.record_orderbook_market_data('ETHUSDT',message_time_ms=stamp,cts_ms=stamp,
        sequence=stamp,update_id=stamp,received_monotonic=clock,received_at=now,
        delivery_lag_ms=0,synchronized=True,generation=1)
    engine.record_price_market_data('ETHUSDT',event_time_ms=stamp,message_time_ms=stamp,
        sequence=stamp,trade_id=str(stamp),received_monotonic=clock,received_at=now,
        delivery_lag_ms=0,price_value=price,source=MARKET_PRICE_SOURCE,connection_generation=1)
    return await engine.process_market_update('ETHUSDT',price,walls,(),walls,event_source='ticker')


async def both_pending(side,tp=1000):
    engine,walls=setup(side,tp)
    await tick(engine,walls,101 if side=='buy' else 99)
    state=engine.export_strategy_states('ETHUSDT')['false_breakout']['scenarios']
    scenarios=sorted(state.values(),key=lambda s:s['wall_price'],reverse=side=='buy')
    for scenario in scenarios:
        await tick(engine,walls,scenario['point_1'])
        await tick(engine,walls,scenario['point_2'])
    return engine,walls,scenarios


class MultipleLevelTests(unittest.TestCase):
    def setUp(self):
        p=patch('script.strategies.record_scenario_event');p.start();self.addCleanup(p.stop)

    def test_independent_scenarios_and_pending_for_each_wall(self):
        async def run():
            for side in ('buy','sell'):
                e,walls,s=await both_pending(side)
                self.assertEqual(len(s),2)
                self.assertEqual(len(e.trade_manager.get_pending_trades()),2)
                self.assertEqual({x['level_price'] for x in s},{x['price'] for x in walls})
                RESULTS.append({'test':'two_independent_pending','side':side,'scenarios':s})
        asyncio.run(run())

    def test_one_wall_chooses_nearest_active_level_not_first_or_broken(self):
        async def run():
            for side in ('buy','sell'):
                e,walls=setup(side)
                base=dict(e.historical_levels['ETHUSDT'][0])
                near=100.01 if side=='buy' else 99.99
                far=100.02 if side=='buy' else 99.98
                broken={**base,'price':100.,'current_phase_side':'below' if side=='buy' else 'above'}
                e.set_historical_levels('ETHUSDT',({**base,'price':far},broken,{**base,'price':near}))
                await tick(e,[walls[0]],101 if side=='buy' else 99)
                state=e.export_strategy_states('ETHUSDT')['false_breakout']['scenarios']
                self.assertEqual(len(state),1)
                chosen,=state.values()
                self.assertEqual(chosen['level_price'],near)
                RESULTS.append({'test':'one_wall_nearest_active','side':side,'chosen':near,'farther':far,'broken':100.})
        asyncio.run(run())

    def test_first_returned_point_opens_and_other_blocks_while_still_open(self):
        async def run():
            for side in ('buy','sell'):
                e,walls,s=await both_pending(side)
                deepest=s[-1]
                await tick(e,walls,deepest['point_1'])
                opened,=e.trade_manager.get_open_trades()
                self.assertEqual(opened['wall_price'],deepest['wall_price'])
                other=next(t for t in e.trade_manager.trades if t is not opened)
                self.assertEqual(other['status'],'pending')
                await tick(e,walls,s[0]['point_1'])
                self.assertEqual(opened['status'],'open')
                self.assertEqual(other['status'],'cancelled')
                self.assertEqual(other['close_reason'],'ENTRY_BLOCKED_BY_OPEN_TRADE')
                await tick(e,walls,s[0]['point_1'])
                terminal=e.export_strategy_states('ETHUSDT')['false_breakout']['scenarios'][other['wall_id']]
                self.assertEqual(terminal['status'],'CANCELLED')
                RESULTS.append({'test':'pair_limit','side':side,'opened_wall':opened['wall_price'],
                                'opened_point_1':deepest['point_1'],'other_wall':other['wall_price'],
                                'other_reason':other['close_reason'],'other_scenario':terminal['status']})
        asyncio.run(run())

    def test_gap_crossing_two_entries_uses_price_order_not_creation_order(self):
        async def run():
            for side in ('buy','sell'):
                e,walls,s=await both_pending(side)
                gap=100.05 if side=='buy' else 99.95
                await tick(e,walls,gap)
                opened,=e.trade_manager.get_open_trades()
                self.assertEqual(opened['wall_price'],s[-1]['wall_price'])
                self.assertEqual(opened['entry_fill_price'],gap)
                RESULTS.append({'test':'gap','side':side,'winner_wall':opened['wall_price'],
                                'planned_point_1':opened['entry_price'],'actual_fill':opened['entry_fill_price']})
        asyncio.run(run())

    def test_other_can_open_later_if_first_closed_before_its_return(self):
        async def run():
            for side in ('buy','sell'):
                e,walls,s=await both_pending(side,tp=5)
                await tick(e,walls,s[-1]['point_1'])
                first,=e.trade_manager.get_open_trades()
                await tick(e,walls,first['take_profit'])
                self.assertEqual(first['status'],'closed')
                await tick(e,walls,s[0]['point_1'])
                second,=e.trade_manager.get_open_trades()
                self.assertEqual(second['wall_price'],s[0]['wall_price'])
                RESULTS.append({'test':'sequential_positions','side':side,'first_wall':first['wall_price'],
                                'second_wall':second['wall_price']})
        asyncio.run(run())


if __name__=='__main__':
    logging.disable(logging.CRITICAL)
    suite=unittest.defaultTestLoader.loadTestsFromTestCase(MultipleLevelTests)
    result=unittest.TextTestRunner(verbosity=2).run(suite)
    (OUT/'multiple_levels_results.json').write_text(json.dumps(RESULTS,ensure_ascii=False,indent=2,default=str),encoding='utf-8')
    raise SystemExit(not result.wasSuccessful())

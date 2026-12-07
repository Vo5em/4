"""Pre-ATR restored scenarios for level/timer compatibility regression tests.

New ATR admissions are tested separately against the unmodified real Engine.
"""
from datetime import datetime,timezone
from time import monotonic
from script.engine import TradingEngine,MARKET_PRICE_SOURCE
from script.settings import PairSettings, TradingSettings
from script.strategies import FalseBreakoutStrategy, StrategyContext

SYMBOL = 'ETHUSDT'


def seed_legacy_observing(engine, wall, level):
    strategy = FalseBreakoutStrategy()
    context = StrategyContext(symbol=engine.pair_settings[next(iter(engine.pair_settings))].symbol,
        last_price=float(wall['price']), stable_walls=(wall,), wall_events=(),
        settings=next(iter(engine.pair_settings.values())),tick_size=.01,
        historical_levels=({**level,'trading_status':'ACTIVE','trading_filter_eligible':True,
                            'price_position':'ABOVE' if wall['side']=='sell' else 'BELOW'},))
    strategy.evaluate(context)
    engine.restore_strategy_states(context.symbol,{'false_breakout':strategy.export_symbol_state(context.symbol)})


def make_engine(repository, *, side='sell', strategy_states=None):
    pair = PairSettings(SYMBOL, max_wall_distance_bps=100,
                        false_breakout_point_1_offset_bps=3,
                        false_breakout_point_2_distance_bps=3,
                        false_breakout_observation_timeout_seconds=600)
    engine = TradingEngine({SYMBOL: pair}, TradingSettings(),
                           enabled_strategies={SYMBOL: {'false_breakout'}},
                           strategy_states=strategy_states, repository=repository)
    engine.instrument_tick_sizes[SYMBOL] = .01
    level = {'price':1000.02 if side=='sell' else 999.98,
             'type':'RESISTANCE' if side=='sell' else 'SUPPORT',
             'touch_count':3, 'timeframe':'5m',
             'phase_origin_known':True, 'current_phase_side':'below' if side=='sell' else 'above',
             'current_phase_touch_count':3, 'confirmed_transitions':[],
             'current_phase_calculated_at':'2026-11-26T10:00:00.123456+00:00'}
    engine.set_historical_levels(SYMBOL, (level,))
    engine.start()
    wall = {'side':side,'price':1000.,'first_seen_at':'engine-snapshot-test-'+side,
            'current_size':100_000.,'wall_ratio':900.,'age':60.}
    if strategy_states is None:
        seed_legacy_observing(engine,wall,level)
    return engine, wall, level


async def create_pending(engine, wall):
    for price in ((999.8,1000.30,1000.61) if wall['side']=='sell' else (1000.2,999.70,999.40)):
        await market_tick(engine,wall,price)
    pending, = engine.trade_manager.get_pending_trades()
    return pending


async def market_tick(engine,wall,price):
    # Production Engine requires fresh ticker/book metadata to execute entries
    # and exits. Supply it via the same recording methods as the feed adapter.
    now=datetime.now(timezone.utc)
    stamp=int(now.timestamp()*1000)
    clock=monotonic()
    engine.record_orderbook_market_data(SYMBOL,message_time_ms=stamp,cts_ms=stamp,
        sequence=stamp,update_id=stamp,received_monotonic=clock,received_at=now,
        delivery_lag_ms=0,synchronized=True,generation=1)
    engine.record_price_market_data(SYMBOL,event_time_ms=stamp,message_time_ms=stamp,
        sequence=stamp,trade_id=str(stamp),received_monotonic=clock,received_at=now,
        delivery_lag_ms=0,price_value=price,source=MARKET_PRICE_SOURCE,connection_generation=1,
        value_updated_at_ms=stamp,value_updated_monotonic=clock)
    return await engine.process_market_update(SYMBOL,price,[wall],(),[wall],event_source='ticker')

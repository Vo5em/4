"""Real Engine -> repository -> PostgreSQL regression, never production.

Enable only with LEVEL_SNAPSHOT_TEST_DATABASE_URL on a local *_test database.
Each test uses a new schema. No production startup, migration or cleanup runs.
"""
import asyncio
from copy import deepcopy
import os
import unittest
from unittest.mock import patch
from uuid import uuid4

os.environ.setdefault('DATABASE_URL','postgresql+asyncpg://127.0.0.1/crypto_bot_test')

from sqlalchemy import select,text
from sqlalchemy.engine import make_url
from sqlalchemy.ext.asyncio import create_async_engine,async_sessionmaker

from database import request as repository
from database.models import Base,MarketPrice,PairStrategyConfig,RuntimeState,VirtualTrade
from tests.level_snapshot_engine_fixture import SYMBOL,make_engine,create_pending,market_tick


@unittest.skipUnless(os.getenv('LEVEL_SNAPSHOT_TEST_DATABASE_URL'),
                     'Set LEVEL_SNAPSHOT_TEST_DATABASE_URL to isolated localhost *_test PostgreSQL')
class EngineLevelSnapshotPostgresTests(unittest.TestCase):
    def test_real_engine_pending_restart_open_closed_and_null_protection(self):
        url=make_url(os.environ['LEVEL_SNAPSHOT_TEST_DATABASE_URL'])
        self.assertEqual(url.drivername,'postgresql+asyncpg')
        self.assertIn(url.host,('127.0.0.1','localhost','::1'))
        self.assertTrue((url.database or '').endswith('_test'))
        self.assertNotIn(url.port,(15432,))

        async def exercise():
            engine_db=create_async_engine(url)
            schema='engine_snapshot_'+uuid4().hex
            try:
                async with engine_db.begin() as connection:
                    await connection.execute(text(f'CREATE SCHEMA "{schema}"'))
                scoped=engine_db.execution_options(schema_translate_map={None:schema})
                async with scoped.begin() as connection:
                    await connection.run_sync(Base.metadata.create_all)
                sessions=async_sessionmaker(scoped,expire_on_commit=False)
                async with sessions() as session:
                    session.add(RuntimeState(id=1,balance_usdt=1000,initial_balance_usdt=1000,
                                             stake_usdt=10,max_open_trades=15,engine_mode='running',initialized=True))
                    session.add(PairStrategyConfig(symbol=SYMBOL,enabled_strategy_ids=['false_breakout'],
                                                   version=1,strategy_state={}))
                    await session.commit()

                async def read_trade(signal_id):
                    async with sessions() as session:
                        row=await session.scalar(select(VirtualTrade).where(VirtualTrade.signal_id==signal_id))
                        self.assertIsNotNone(row)
                        return repository._trade_dict(row)

                def check_snapshot(trade,expected):
                    self.assertEqual(trade['historical_level_price'],expected['level_price'])
                    self.assertEqual(trade['historical_level_type'],expected['level_type'])
                    self.assertEqual(trade['historical_level_status'],'ACTIVE')
                    self.assertAlmostEqual(trade['wall_level_distance_bps'],expected['level_distance_bps'])
                    self.assertEqual(trade['historical_level_detected_at'].isoformat(),expected['level_detected_at'])
                    self.assertEqual(trade['strategy_metadata']['scenario']['level_price'],expected['level_price'])

                with (patch.object(repository,'async_session',sessions),
                      patch('script.strategies.record_scenario_event')):
                    for side in ('sell','buy'):
                        engine,wall,source_level=make_engine(repository,side=side)
                        pending=await create_pending(engine,wall)
                        saved=await read_trade(pending['signal_id'])
                        self.assertEqual(saved['status'],'pending')
                        self.assertIsInstance(saved['strategy_metadata'],dict)
                        expected=deepcopy(saved['strategy_metadata']['scenario'])
                        self.assertEqual(expected['level_price'],source_level['price'])
                        check_snapshot(saved,expected)

                        # Restart from data freshly read from PostgreSQL.
                        async with sessions() as session:
                            config=await session.get(PairStrategyConfig,SYMBOL)
                            state=deepcopy(config.strategy_state)
                            balance=(await session.get(RuntimeState,1)).balance_usdt
                            last=(await session.get(MarketPrice,SYMBOL)).last_price
                        restarted,_,_=make_engine(repository,side=side,strategy_states={SYMBOL:state})
                        restarted.trade_manager.restore_state([saved],balance,{SYMBOL:last})
                        refreshed={**source_level,'price':source_level['price']+.02,
                                   'current_phase_calculated_at':'2026-11-26T11:00:00+00:00'}
                        restarted.set_historical_levels(SYMBOL,(refreshed,))
                        # First tick arms after restart, reverse P1 tick opens.
                        await market_tick(restarted,wall,expected['point_2'])
                        await market_tick(restarted,wall,expected['point_1'])
                        opened=await read_trade(saved['signal_id'])
                        self.assertEqual(opened['status'],'open')
                        check_snapshot(opened,expected)

                        await market_tick(restarted,wall,opened['take_profit'])
                        closed=await read_trade(saved['signal_id'])
                        self.assertEqual(closed['status'],'closed')
                        check_snapshot(closed,expected)
                        async with sessions() as session:
                            terminal=(await session.get(PairStrategyConfig,SYMBOL)).strategy_state
                        self.assertEqual(terminal['false_breakout']['scenarios'][closed['wall_id']]['terminal_at'],
                                         closed['closed_at'].isoformat())
                        metadata=deepcopy(closed['strategy_metadata'])

                        # Partial save must never erase columns or JSON.
                        await repository.save_trades([{'signal_id':saved['signal_id'],
                            'strategy_metadata':None, **{key:None for key in repository._HISTORICAL_LEVEL_FIELDS}}],balance)
                        protected=await read_trade(saved['signal_id'])
                        check_snapshot(protected,expected)
                        self.assertEqual(protected['strategy_metadata'],metadata)

                        # Legacy row has no facts to reconstruct; leave NULL.
                        legacy={**closed,'signal_id':'legacy-'+side,'wall_id':'legacy-wall-'+side,
                                'strategy_metadata':None,**{key:None for key in repository._HISTORICAL_LEVEL_FIELDS}}
                        await repository.save_trades([legacy],balance)
                        await repository.save_trades([{'signal_id':legacy['signal_id'],'status':'closed'}],balance)
                        old=await read_trade(legacy['signal_id'])
                        self.assertIsNone(old['strategy_metadata'])
                        for key in repository._HISTORICAL_LEVEL_FIELDS:
                            self.assertIsNone(old[key])
            finally:
                # Leave evidence in isolated schema; no DROP/TRUNCATE/DELETE.
                await engine_db.dispose()

        asyncio.run(exercise())


if __name__=='__main__':
    unittest.main()

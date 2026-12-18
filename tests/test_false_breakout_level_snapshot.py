from tests.exit_policy_fixtures import use_legacy_exit_policy
"""Chosen Trendln snapshot survives real strategy/execution/repository paths.

SQLite is disposable and in memory; no application startup or network is used.
The session facade runs the existing async repository against a real SQLAlchemy
session, so JSON is committed and reloaded rather than retained by reference.
"""
from copy import deepcopy
from dataclasses import replace
from datetime import datetime, timedelta, timezone
import json
import os
from pathlib import Path
import unittest
from unittest.mock import patch
from uuid import uuid4

os.environ.setdefault("DATABASE_URL", "postgresql+asyncpg://127.0.0.1/crypto_bot_test")

from sqlalchemy import create_engine, select, text
from sqlalchemy.engine import make_url
from sqlalchemy.ext.asyncio import create_async_engine
from sqlalchemy.orm import Session

from database import request as repository
from database.models import MarketPrice, PairStrategyConfig, RuntimeState, VirtualTrade
from script.settings import PairSettings, TradingSettings
from script.strategies import FalseBreakoutStrategy, StrategyContext
from script.trade_manager import TradeManager


def run_immediate(coroutine):
    # LocalSession awaits complete synchronously; no event loop or sockets.
    try:
        coroutine.send(None)
    except StopIteration as completed:
        return completed.value
    finally:
        coroutine.close()
    raise AssertionError("Local repository session unexpectedly suspended")


class LocalSession:
    """Async repository interface over a disposable synchronous SQLite session."""
    def __init__(self, engine):
        self.session = Session(engine)

    async def __aenter__(self):
        return self

    async def __aexit__(self, *args):
        self.session.close()

    async def scalar(self, statement):
        return self.session.scalar(statement)

    async def get(self, model, key):
        return self.session.get(model, key)

    def add(self, row):
        self.session.add(row)

    async def commit(self):
        self.session.commit()


class FalseBreakoutLevelSnapshotTests(unittest.TestCase):
    def setUp(self):
        use_legacy_exit_policy(self)
        self.engine = create_engine("sqlite:///:memory:")
        for table in (VirtualTrade.__table__, RuntimeState.__table__, PairStrategyConfig.__table__, MarketPrice.__table__):
            table.create(self.engine)
        self.addCleanup(self.engine.dispose)
        self.sessions = patch.object(repository, "async_session", lambda: LocalSession(self.engine))
        self.sessions.start()
        self.addCleanup(self.sessions.stop)
        journal = patch("script.strategies.record_scenario_event")
        journal.start()
        self.addCleanup(journal.stop)

    def context(self, side="sell", *, timestamp=True):
        settings = PairSettings(
            "ETHUSDT", max_wall_distance_bps=100,
            max_wall_level_distance_bps=13,
            false_breakout_point_1_offset_bps=3,
            false_breakout_point_2_distance_bps=3,
            false_breakout_observation_timeout_seconds=600,
        )
        level = {
            "price": 1000.02 if side == "sell" else 999.98,
            "type": "RESISTANCE" if side == "sell" else "SUPPORT",
            "trading_status": "ACTIVE", "trading_filter_eligible": True,
            "price_position": "ABOVE" if side == "sell" else "BELOW",
            "touch_count": 3, "timeframe": "5m",
        }
        if timestamp:
            level["current_phase_calculated_at"] = "2026-11-24T10:00:00.123456+00:00"
        # Wrong type, broken and farther levels must never be the saved choice.
        farther = {**level, "price": 1000.08 if side == "sell" else 999.92}
        broken = {**level, "price": 1000, "trading_status": "BROKEN", "trading_filter_eligible": False}
        wrong_type = {**level, "price": 1000, "type": "SUPPORT" if side == "sell" else "RESISTANCE"}
        wall = {"side": side, "price": 1000., "first_seen_at": "snapshot-test",
                "current_size": 100_000., "wall_ratio": 900., "age": 60.}
        return StrategyContext(
            symbol="ETHUSDT", last_price=999.8 if side == "sell" else 1000.2,
            stable_walls=(wall,), wall_events=(), settings=settings,
            historical_levels=(farther, broken, wrong_type, level), tick_size=.01,
        )

    def test_real_engine_payload_persists_the_chosen_level(self):
        from tests.level_snapshot_engine_fixture import make_engine, create_pending
        engine, wall, level = make_engine(repository)
        pending = run_immediate(create_pending(engine, wall))
        saved = self.reload(pending, engine.trade_manager)
        self.assertIsInstance(saved['strategy_metadata'], dict)
        self.assertEqual(saved['historical_level_price'], level['price'])
        self.assert_columns(saved, saved['strategy_metadata']['scenario'])

    @staticmethod
    def snapshot(scenario):
        return {k: scenario.get(k) for k in (
            "level_price", "level_type", "level_status", "level_detected_at", "level_distance_bps",
        )}

    def assert_columns(self, trade, scenario):
        self.assertEqual(trade["historical_level_price"], scenario["level_price"])
        self.assertEqual(trade["historical_level_type"], scenario["level_type"])
        self.assertEqual(trade["historical_level_status"], scenario["level_status"])
        self.assertAlmostEqual(trade["wall_level_distance_bps"], scenario["level_distance_bps"])
        # SQLite drops tzinfo; PostgreSQL TIMESTAMPTZ is checked separately.
        self.assertEqual(trade["historical_level_detected_at"].replace(tzinfo=None),
                         datetime.fromisoformat(scenario["level_detected_at"]).replace(tzinfo=None))

    def reload(self, trade, manager, strategy=None):
        if strategy is None:
            run_immediate(repository.save_trades([trade], manager.balance_usdt))
        else:
            run_immediate(repository.save_trades_with_strategy_states(
                [trade], manager.balance_usdt, "running",
                {"ETHUSDT": {"false_breakout": strategy.export_symbol_state("ETHUSDT")}},
            ))
        with Session(self.engine) as session:
            row = session.scalar(select(VirtualTrade).where(VirtualTrade.signal_id == trade["signal_id"]))
            return repository._trade_dict(row)

    def test_chosen_level_survives_refresh_pending_open_closed_and_restart(self):
        for side in ("sell", "buy"):
            with self.subTest(side=side):
                ctx = self.context(side)
                strategy = FalseBreakoutStrategy()
                strategy.evaluate(ctx)
                state = strategy.export_symbol_state("ETHUSDT")
                wall_id, scenario = next(iter(state["scenarios"].items()))
                original = self.snapshot(scenario)
                self.assertEqual(original["level_price"], ctx.historical_levels[-1]["price"])
                self.assertEqual(original["level_type"], ctx.historical_levels[-1]["type"])
                self.assertEqual(original["level_status"], "ACTIVE")
                self.assertEqual(original["level_detected_at"], "2026-11-24T10:00:00.123456+00:00")
                self.assertAlmostEqual(original["level_distance_bps"], abs(1000-original["level_price"])/original["level_price"]*10000)

                # Even mutation/replacement of the source snapshot cannot alter
                # the scalar facts captured at scenario formation.
                for level in ctx.historical_levels:
                    level.update(price=1000.04, trading_status="BROKEN",
                                 current_phase_calculated_at="2026-11-24T11:00:00+00:00")
                refreshed = ({"price": 1000.01, "type": original["level_type"],
                              "trading_status": "ACTIVE", "trading_filter_eligible": True,
                              "price_position": "ABOVE" if side == "sell" else "BELOW",
                              "touch_count": 9, "current_phase_calculated_at": "2026-11-24T12:00:00+00:00"},)
                p1, p2 = scenario["point_1"], scenario["point_2"]
                strategy.evaluate(replace(ctx, last_price=p1, historical_levels=refreshed))
                signal, = strategy.evaluate(replace(ctx, last_price=p2, historical_levels=refreshed))
                self.assertEqual(self.snapshot(signal.strategy_metadata["scenario"]), original)
                manager = TradeManager(TradingSettings())
                manager.last_prices["ETHUSDT"] = p2
                pending = manager.create_trade(signal, ctx.settings, stake_usdt=10)
                self.assertEqual(pending["status"], "pending")
                self.assert_columns(pending, original)
                restored = self.reload(pending, manager, strategy)
                self.assert_columns(restored, original)
                self.assertEqual(self.snapshot(restored["strategy_metadata"]["scenario"]), original)
                with Session(self.engine) as session:
                    saved = session.get(PairStrategyConfig, "ETHUSDT").strategy_state
                    self.assertEqual(self.snapshot(saved["false_breakout"]["scenarios"][wall_id]), original)
                # Restart both components from the committed JSON values.
                strategy.restore_symbol_state("ETHUSDT", saved["false_breakout"])
                manager.restore_state([restored], manager.balance_usdt, {"ETHUSDT": p2})
                manager.on_price("ETHUSDT", p2)  # re-arm after restart
                manager.on_price("ETHUSDT", p1)
                opened = manager.trades[0]
                self.assertEqual(opened["status"], "open")
                restored_open = self.reload(opened, manager)
                self.assert_columns(restored_open, original)
                self.assertEqual(self.snapshot(restored_open["strategy_metadata"]["scenario"]), original)
                # Another Trendln update while the position is OPEN.
                strategy.evaluate(replace(ctx, last_price=p1, historical_levels=refreshed, trade_states=(opened,)))
                manager.on_price("ETHUSDT", opened["take_profit"])
                self.assertEqual(opened["status"], "closed")
                closed = self.reload(opened, manager)
                self.assert_columns(closed, original)
                self.assertEqual(self.snapshot(closed["strategy_metadata"]["scenario"]), original)
                self.assertEqual(closed["close_reason"], "TAKE_PROFIT")
                # Even erroneous later payloads cannot overwrite the INSERT
                # snapshot with a refreshed level or NULL values.
                overwritten = {**opened, "historical_level_price": 42.,
                               "strategy_metadata": None,
                               "historical_level_type": "SUPPORT",
                               "historical_level_status": "BROKEN",
                               "historical_level_detected_at": None,
                               "wall_level_distance_bps": None}
                protected = self.reload(overwritten, manager)
                self.assert_columns(protected, original)
                self.assertEqual(self.snapshot(protected['strategy_metadata']['scenario']), original)

    def test_missing_calculation_time_is_null_not_scenario_creation_time(self):
        ctx = self.context(timestamp=False)
        strategy = FalseBreakoutStrategy()
        strategy.evaluate(ctx)
        scenario, = strategy.export_symbol_state("ETHUSDT")["scenarios"].values()
        self.assertIsNone(scenario["level_detected_at"])
        strategy.evaluate(replace(ctx, last_price=scenario["point_1"]))
        signal, = strategy.evaluate(replace(ctx, last_price=scenario["point_2"]))
        manager = TradeManager(TradingSettings())
        manager.last_prices["ETHUSDT"] = scenario["point_2"]
        trade = manager.create_trade(signal, ctx.settings, stake_usdt=10)
        saved = self.reload(trade, manager)
        self.assertIsNone(saved["historical_level_detected_at"])
        self.assertEqual(saved["historical_level_price"], scenario["level_price"])

    def test_restored_existing_scenarios_are_not_backfilled(self):
        ctx = self.context()
        initial = FalseBreakoutStrategy()
        initial.evaluate(ctx)
        state = initial.export_symbol_state("ETHUSDT")
        wall_id, = state["scenarios"]
        state["scenarios"][wall_id].pop("level_detected_at")
        for status in ("OBSERVING", "POINT_1_REACHED", "PENDING", "OPEN"):
            with self.subTest(status=status):
                legacy = deepcopy(state)
                legacy["scenarios"][wall_id]["status"] = status
                if status in {"POINT_1_REACHED", "PENDING"}:
                    first = datetime.now(timezone.utc)
                    legacy["scenarios"][wall_id]["point_1_reached_at"] = first.isoformat()
                    legacy["scenarios"][wall_id]["p1_to_entry_deadline_at"] = (first + timedelta(seconds=600)).isoformat()
                strategy = FalseBreakoutStrategy()
                strategy.restore_symbol_state("ETHUSDT", legacy)
                strategy.evaluate(replace(ctx, price_updated=False))
                self.assertEqual(strategy.export_symbol_state("ETHUSDT"), legacy)
                self.assertNotIn("level_detected_at", legacy["scenarios"][wall_id])

    def test_legacy_trade_without_snapshot_stays_null_through_repository(self):
        ctx = self.context()
        strategy = FalseBreakoutStrategy()
        strategy.evaluate(ctx)
        scenario, = strategy.export_symbol_state("ETHUSDT")["scenarios"].values()
        strategy.evaluate(replace(ctx, last_price=scenario["point_1"]))
        signal, = strategy.evaluate(replace(ctx, last_price=scenario["point_2"]))
        signal = replace(signal, strategy_metadata=None)
        manager = TradeManager(TradingSettings())
        manager.last_prices["ETHUSDT"] = scenario["point_2"]
        trade = manager.create_trade(signal, ctx.settings, stake_usdt=10)
        restored = self.reload(trade, manager)
        self.assertIsNone(restored["strategy_metadata"])
        for field in repository._HISTORICAL_LEVEL_FIELDS:
            self.assertIsNone(restored[field])

    def test_existing_pending_with_metadata_is_not_backfilled_on_open_or_close(self):
        ctx = self.context()
        strategy = FalseBreakoutStrategy()
        strategy.evaluate(ctx)
        scenario, = strategy.export_symbol_state("ETHUSDT")["scenarios"].values()
        strategy.evaluate(replace(ctx, last_price=scenario["point_1"]))
        signal, = strategy.evaluate(replace(ctx, last_price=scenario["point_2"]))
        manager = TradeManager(TradingSettings())
        manager.last_prices["ETHUSDT"] = scenario["point_2"]
        trade = manager.create_trade(signal, ctx.settings, stake_usdt=10)
        metadata = deepcopy(trade["strategy_metadata"])
        # Simulate an existing row from before the migration, with JSON but
        # no physical snapshot. This is not a new trade to backfill.
        values = repository._virtual_trade_values(trade, is_insert=True)
        for field in repository._HISTORICAL_LEVEL_FIELDS:
            values.pop(field, None)
        with Session(self.engine) as session:
            session.add(VirtualTrade(**values))
            session.commit()
        restored = self.reload(trade, manager)
        self.assertEqual(restored["strategy_metadata"], metadata)
        manager.restore_state([restored], manager.balance_usdt, {"ETHUSDT": scenario["point_2"]})
        manager.on_price("ETHUSDT", scenario["point_2"])
        manager.on_price("ETHUSDT", scenario["point_1"])
        self.assertEqual(manager.trades[0]["status"], "open")
        opened = self.reload(manager.trades[0], manager)
        manager.on_price("ETHUSDT", manager.trades[0]["take_profit"])
        self.assertEqual(manager.trades[0]["status"], "closed")
        closed = self.reload(manager.trades[0], manager)
        for row in (restored, opened, closed):
            for field in repository._HISTORICAL_LEVEL_FIELDS:
                self.assertIsNone(row[field])
            self.assertEqual(row["strategy_metadata"]["scenario"], metadata["scenario"])


@unittest.skipUnless(
    os.getenv("RUN_POSTGRES_INTEGRATION") == "1",
    "Requires explicitly enabled disposable localhost *_test PostgreSQL",
)
class PostgreSQLLevelSnapshotColumnTests(unittest.TestCase):
    def setUp(self):
        use_legacy_exit_policy(self)

    def test_nullable_physical_columns_and_idempotent_migration(self):
        url = make_url(os.environ["DATABASE_URL"])
        self.assertEqual(url.drivername, "postgresql+asyncpg")
        self.assertIn(url.host, {"localhost", "127.0.0.1", "::1"})
        self.assertTrue((url.database or "").endswith("_test"))

        async def exercise():
            engine = create_async_engine(url)
            try:
                async with engine.connect() as connection:
                    transaction = await connection.begin()
                    try:
                        schema = "fb_level_snapshot_test_" + uuid4().hex
                        await connection.execute(text(f'CREATE SCHEMA "{schema}"'))
                        await connection.execute(text(f'SET LOCAL search_path TO "{schema}"'))
                        await connection.execute(text(
                            "CREATE TABLE virtual_trades (id integer PRIMARY KEY, strategy_metadata json)"
                        ))
                        metadata = {"scenario": {"level_price": 999.98}}
                        await connection.execute(text(
                            "INSERT INTO virtual_trades VALUES (1, CAST(:data AS json))"
                        ), {"data": json.dumps(metadata)})
                        migration = (Path(__file__).resolve().parents[1] / "database/migrations/20261125_virtual_trade_historical_level_columns.sql").read_text(encoding="utf-8")
                        # Use the exact DDL in a unique rolled-back test schema;
                        # never target public or commit the test transaction.
                        ddl = migration[migration.index("ALTER TABLE"):migration.index("COMMIT;")]
                        ddl = ddl.replace("public.virtual_trades", f'"{schema}".virtual_trades')
                        await connection.execute(text(ddl))
                        await connection.execute(text(ddl))
                        columns = (await connection.execute(text(
                            "SELECT column_name, data_type, is_nullable, column_default "
                            "FROM information_schema.columns WHERE table_schema=:schema AND table_name='virtual_trades'"
                        ), {"schema": schema})).all()
                        types = {row[0]: row[1:] for row in columns}
                        expected = {
                            "historical_level_price": "numeric", "historical_level_type": "text",
                            "historical_level_status": "text", "historical_level_detected_at": "timestamp with time zone",
                            "wall_level_distance_bps": "numeric",
                        }
                        for name, dtype in expected.items():
                            self.assertEqual(tuple(types[name]), (dtype, "YES", None))
                        fields = ", ".join(expected)
                        old = (await connection.execute(text(f"SELECT {fields} FROM virtual_trades WHERE id=1"))).one()
                        self.assertEqual(tuple(old), (None,)*5)
                        await connection.execute(text(
                            "INSERT INTO virtual_trades (id, historical_level_price, historical_level_type, "
                            "historical_level_status, historical_level_detected_at, wall_level_distance_bps) "
                            "VALUES (2,1000.02,'RESISTANCE','ACTIVE','2026-11-24T10:00:00.123456+00:00',0.199996)"
                        ))
                        new = (await connection.execute(text(f"SELECT {fields} FROM virtual_trades WHERE id=2"))).one()
                        self.assertEqual(float(new[0]), 1000.02)
                        self.assertEqual(new[1:3], ("RESISTANCE", "ACTIVE"))
                        self.assertEqual(new[3], datetime.fromisoformat("2026-11-24T10:00:00.123456+00:00"))
                        self.assertEqual(float(new[4]), .199996)
                        old_json = (await connection.execute(text("SELECT strategy_metadata FROM virtual_trades WHERE id=1"))).scalar_one()
                        self.assertEqual(old_json, metadata)
                    finally:
                        await transaction.rollback()
            finally:
                await engine.dispose()

        import asyncio
        asyncio.run(exercise())


if __name__ == "__main__":
    unittest.main()

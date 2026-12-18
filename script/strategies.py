from dataclasses import dataclass
from copy import deepcopy
from datetime import datetime, timezone
import hashlib
import re
from typing import Protocol
import logging

from .settings import PairSettings
from .atr_geometry import ATRGeometry, ATRGeometryError
from .adaptive_exits import plan_adaptive_exit
from .atr_exits import freeze_exit_policy, scenario_policy, policy_bps, policy_levels, admission_rejection
from .trade_levels import (
    FALSE_BREAKOUT_PENDING_TIMEOUT_SECONDS,
    calculate_false_breakout_points, calculate_levels_from_entry,
)
from .strategy_journal import record_scenario_event
from .false_breakout_timeout import (
    DEFAULT_P1_TO_ENTRY_TIMEOUT_SECONDS, p1_deadline, p1_expiry_reason, utc_timestamp,
)

DEFAULT_STRATEGY_ID = "stable_wall_v1"
BOUNCE_STRATEGY_ID = "bounce"
BREAKOUT_STRATEGY_ID = "breakout"
FALSE_BREAKOUT_STRATEGY_ID = "false_breakout"
COMBINED_STRATEGY_ID = "combined"
logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class StrategyContext:
    symbol: str
    last_price: float
    stable_walls: tuple[dict, ...]
    wall_events: tuple[dict, ...]
    settings: PairSettings
    now: float | None = None
    price_updated: bool = True
    historical_levels: tuple[dict, ...] = ()
    closed_candles: tuple[dict, ...] = ()
    trade_states: tuple[dict, ...] = ()
    tick_size: float | None = None
    default_take_profit_bps: float = 5.0
    default_stop_loss_bps: float = 5.0
    false_breakout_p1_to_entry_timeout_seconds: float = DEFAULT_P1_TO_ENTRY_TIMEOUT_SECONDS
    price_event_at: datetime | None = None
    # Engine always requires ATR for new False Breakout scenarios. Pure legacy
    # strategy callers/restored pre-ATR state keep their original geometry.
    atr_required: bool = False
    atr_geometry: ATRGeometry | None = None


@dataclass(frozen=True)
class TradeSignal:
    strategy_id: str
    symbol: str
    wall_side: str
    wall_price: float
    wall_id: str
    wall_size: float
    wall_ratio: float
    side: str | None = None
    entry_price: float | None = None
    stop_loss: float | None = None
    take_profit: float | None = None
    entry_mode: str | None = None
    entry_trigger_direction: str | None = None
    level_policy_strategy_id: str | None = None
    take_profit_bps: float | None = None
    stop_loss_bps: float | None = None
    false_breakout_phase: str | None = None
    tick_size: float | None = None
    strategy_metadata: dict | None = None


class TradingStrategy(Protocol):
    """Contract implemented by each independently pluggable strategy."""

    strategy_id: str

    def evaluate(self, context: StrategyContext) -> list[TradeSignal]:
        """Return new virtual-trade signals for the current market snapshot."""


class StrategyRegistry:
    def __init__(self) -> None:
        self._strategies: dict[str, TradingStrategy] = {}

    @property
    def strategy_ids(self) -> tuple[str, ...]:
        return tuple(self._strategies)

    def register(self, strategy: TradingStrategy) -> None:
        strategy_id = getattr(strategy, "strategy_id", None)
        if not isinstance(strategy_id, str) or re.fullmatch(
            r"[A-Za-z0-9][A-Za-z0-9_.-]{0,59}", strategy_id
        ) is None:
            raise ValueError(
                "strategy_id must start with a letter or digit and contain only "
                "letters, digits, dots, underscores, or hyphens (up to 60 characters)"
            )
        if strategy.strategy_id in self._strategies:
            raise ValueError(f"Strategy already registered: {strategy.strategy_id}")
        self._strategies[strategy.strategy_id] = strategy

    def get_enabled(self, strategy_ids: set[str] | None = None) -> tuple[TradingStrategy, ...]:
        if strategy_ids is None:
            return tuple(self._strategies.values())
        unknown = strategy_ids.difference(self._strategies)
        if unknown:
            raise KeyError(f"Unknown strategies: {', '.join(sorted(unknown))}")
        return tuple(
            strategy
            for key, strategy in self._strategies.items()
            if key in strategy_ids
        )


class StableWallStrategy:
    """Legacy identifier kept for persisted configurations; stability alone is not a signal."""

    strategy_id = DEFAULT_STRATEGY_ID

    def evaluate(self, context: StrategyContext) -> list[TradeSignal]:
        return self.evaluate_with_diagnostics(context)[0]

    def evaluate_with_diagnostics(
        self, context: StrategyContext
    ) -> tuple[list[TradeSignal], list[dict]]:
        # This persisted legacy strategy is intentionally observational: wall
        # stability by itself has never been an entry signal.
        return [], [{
            "strategy_id": self.strategy_id,
            "wall_id": _wall_id(context.symbol, wall),
            "side": wall["side"], "price": float(wall["price"]),
            "notional": float(wall.get("current_size", wall.get("initial_size", 0))),
            "age_seconds": float(wall.get("age", 0)),
            "wall_passed": True, "evaluated": True,
            "signal_formed": False, "signal_accepted": False,
            "conditions": [],
            "reasons": ["Наблюдательный режим: стабильная стена сама по себе не создаёт сигнал."],
        } for wall in context.stable_walls]


def _wall_id(symbol: str, wall: dict) -> str:
    identity = wall.get("first_seen_at", wall.get("first_seen", "unknown"))
    return f"{symbol}:{wall['side']}:{float(wall['price']):.12g}:{identity}"


class BounceStrategy:
    """Maintain one pending plan for each eligible stable BID and ASK wall."""

    strategy_id = BOUNCE_STRATEGY_ID

    def __init__(self) -> None:
        self._states: dict[str, dict] = {}

    def reset_symbol(self, symbol: str) -> None:
        prefix = f"{symbol.upper()}:"
        self._states = {key: value for key, value in self._states.items() if not key.startswith(prefix)}

    def evaluate(self, context: StrategyContext) -> list[TradeSignal]:
        return self.evaluate_with_diagnostics(context)[0]

    def evaluate_with_diagnostics(
        self, context: StrategyContext
    ) -> tuple[list[TradeSignal], list[dict]]:
        return _wall_plan_signals(context, self.strategy_id, level_policy=self.strategy_id)


class BreakoutStrategy:
    """Maintain one pending plan for each eligible stable BID and ASK wall."""

    strategy_id = BREAKOUT_STRATEGY_ID

    def __init__(self) -> None:
        self._states: dict[str, dict] = {}

    def reset_symbol(self, symbol: str) -> None:
        prefix = f"{symbol.upper()}:"
        self._states = {key: value for key, value in self._states.items() if not key.startswith(prefix)}

    def evaluate(self, context: StrategyContext) -> list[TradeSignal]:
        return self.evaluate_with_diagnostics(context)[0]

    def evaluate_with_diagnostics(
        self, context: StrategyContext
    ) -> tuple[list[TradeSignal], list[dict]]:
        return _wall_plan_signals(context, self.strategy_id, level_policy=self.strategy_id)


class CombinedStrategy:
    """Choose exactly one existing wall strategy according to library touches."""

    strategy_id = COMBINED_STRATEGY_ID

    def evaluate(self, context: StrategyContext) -> list[TradeSignal]:
        return self.evaluate_with_diagnostics(context)[0]

    def evaluate_with_diagnostics(self, context: StrategyContext):
        return _wall_plan_signals(context, self.strategy_id, combined=True)


class FalseBreakoutStrategy:
    """Track a wall-triggered two-point scenario, then emit one reverse PENDING."""

    strategy_id = FALSE_BREAKOUT_STRATEGY_ID

    def __init__(self) -> None:
        self._scenarios: dict[str, dict[str, dict]] = {}
        self._previous_prices: dict[str, float] = {}
        self._counters: dict[str, dict[str, int]] = {}
        self._active_rejections: dict[str, dict[str, str]] = {}
        self._ended_wall_lifecycles: dict[str, dict[str, dict]] = {}

    def restore_symbol_state(self, symbol: str, state: dict | None) -> None:
        symbol = symbol.upper()
        scenarios = (state or {}).get("scenarios", {})
        self._scenarios[symbol] = {
            str(key): deepcopy(value) for key, value in scenarios.items()
            if isinstance(value, dict)
        }
        self._previous_prices.pop(symbol, None)
        self._ended_wall_lifecycles[symbol] = {
            str(key): dict(value) for key, value in (state or {}).get("ended_wall_lifecycles", {}).items()
            if isinstance(value, dict)
        }
        self._counters[symbol] = {
            key: int(value) for key, value in (state or {}).get("counters", {}).items()
            if key in {"created", "cancelled", "completed"}
        }

    def export_symbol_state(self, symbol: str) -> dict:
        symbol = symbol.upper()
        state = {
            "scenarios": {
                key: deepcopy(value) for key, value in sorted(self._scenarios.get(symbol, {}).items())
            },
            "counters": dict(self._counters.get(symbol, {})),
        }
        ended = self._ended_wall_lifecycles.get(symbol)
        if ended:
            state["ended_wall_lifecycles"] = {key: dict(value) for key, value in ended.items()}
        return state

    def reset_price_tracking(self, symbol: str) -> None:
        self._previous_prices.pop(symbol.upper(), None)

    def reset_symbol(self, symbol: str) -> None:
        self.reset_price_tracking(symbol)

    def get_wall_lifecycle_identities(self, symbol):
        identities = {}
        for wall_id, scenario in self._scenarios.get(symbol.upper(), {}).items():
            if scenario.get("wall_lifecycle_ended"):
                continue
            parts = wall_id.split(":", 3)
            if len(parts) == 4 and parts[0].upper() == symbol.upper():
                try:
                    key = (scenario["wall_side"], float(scenario["wall_price"]))
                except (KeyError, TypeError, ValueError):
                    continue
                identities[key] = parts[3]
        return identities

    def filter_ended_wall_lifecycles(self, symbol, identities):
        # A retained cancelled/closed DB row must not seed an identity whose
        # actual disappearance was observed before restart. One marker per
        # physical price suffices; newer UTC lifecycle IDs remain independent.
        ended = self._ended_wall_lifecycles.get(symbol.upper(), {})
        for key, identity in list(identities.items()):
            marker = ended.get(f"{key[0]}:{key[1]:.12g}")
            if not marker:
                continue
            same = identity == str(marker.get("wall_id", "")).split(":", 3)[-1]
            try:
                older = utc_timestamp(identity) <= utc_timestamp(marker["ended_at"])
            except (TypeError, ValueError, KeyError):
                older = False
            if same or older:
                identities.pop(key)

    def _expire_scenario(self, symbol, scenario, now, limit, trade=None):
        status = scenario.get("status")
        if status in {"OPEN", "COMPLETED", "CANCELLED"}:
            return False
        if trade is not None and trade.get("status") in {"open", "closed", "cancelled"}:
            return False
        if status == "OBSERVING" and not scenario.get("point_1_reached_at"):
            return False
        reason = p1_expiry_reason(scenario, now, limit)
        if reason is None:
            scenario.setdefault("p1_to_entry_timeout_seconds", limit)
            scenario.setdefault("p1_to_entry_deadline_at", p1_deadline(scenario, limit).isoformat())
            return False
        scenario["cancel_reason"] = reason
        scenario["terminal_at"] = now.isoformat()
        self._set_status(symbol, scenario, "CANCELLED")
        counters = self._counters.setdefault(symbol, {})
        counters["cancelled"] = counters.get("cancelled", 0) + 1
        return True

    def expire_scenarios(self, now, limit, trades):
        """Clock-only sweep, also when no fresh price/book event is available."""
        by_wall = {(t.get("symbol"), t.get("wall_id")): t for t in trades
                   if t.get("strategy_id") == self.strategy_id}
        count = 0
        for symbol, scenarios in self._scenarios.items():
            for wall_id, scenario in scenarios.items():
                trade = by_wall.get((symbol, wall_id))
                if (scenario.get("status") == "PENDING" and trade is not None
                        and trade.get("status") == "cancelled"):
                    scenario["cancel_reason"] = trade.get("close_reason")
                    scenario["terminal_reason"] = trade.get("close_reason")
                    scenario["terminal_at"] = utc_timestamp(trade["closed_at"]).isoformat()
                    self._set_status(symbol, scenario, "CANCELLED")
                    counters = self._counters.setdefault(symbol, {})
                    counters["cancelled"] = counters.get("cancelled", 0) + 1
                else:
                    count += self._expire_scenario(symbol, scenario, now, limit, trade)
        return count

    def evaluate(self, context: StrategyContext) -> list[TradeSignal]:
        return self.evaluate_with_diagnostics(context)[0]

    def evaluate_with_diagnostics(self, context: StrategyContext):
        symbol = context.symbol.upper()
        scenarios = self._scenarios.setdefault(symbol, {})
        counters = self._counters.setdefault(symbol, {"created": 0, "cancelled": 0, "completed": 0})
        rejected = self._active_rejections.setdefault(symbol, {})
        now = datetime.now(timezone.utc)
        previous_price = self._previous_prices.get(symbol)
        signals: list[TradeSignal] = []
        traces = []
        stable_by_id = {_wall_id(symbol, wall): wall for wall in context.stable_walls}
        trades_by_wall = {
            str(trade.get("wall_id")): trade for trade in context.trade_states
            if str(trade.get("symbol", "")).upper() == symbol
            and trade.get("strategy_id") == self.strategy_id
        }

        admission_settings = context.settings
        geometry = context.atr_geometry
        atr_admission = not context.atr_required
        if geometry is not None:
            try:
                geometry.require_current(now, context.price_event_at)
                geometry.require_current(now)
                admission_settings = geometry.settings(context.settings)
                atr_admission = True
            except ATRGeometryError:
                atr_admission = False
        point_1_bps = admission_settings.false_breakout_point_1_offset_bps
        point_2_bps = admission_settings.false_breakout_point_2_distance_bps
        observation_timeout = context.settings.false_breakout_observation_timeout_seconds
        created_this_update = set()
        if (atr_admission and context.tick_size and point_1_bps is not None and point_2_bps is not None
                and observation_timeout is not None):
            for wall_id, wall in stable_by_id.items():
                if geometry is not None and wall.get('atr_geometry_id') != geometry.snapshot_id:
                    continue  # Never mix a new level/ATR with an older Scanner radius.
                raw_level = nearest_matching_level(
                    wall, context.historical_levels,
                    admission_settings.max_wall_level_distance_bps,
                )
                level = nearest_matching_level(
                    wall, context.historical_levels,
                    admission_settings.max_wall_level_distance_bps,
                    active_only=True,
                )
                if level is None and raw_level is not None:
                    # Existing OBSERVING/POINT_1/PENDING scenarios are handled
                    # below and are never invalidated by a later toggle.
                    reason = (
                        f"level rejected: status={raw_level.get('trading_status')}; "
                        f"position={raw_level.get('price_position')}; "
                        f"eligible={raw_level.get('trading_filter_eligible')}"
                    )
                    traces.append({
                        "strategy_id": self.strategy_id, "wall_id": wall_id,
                        "side": wall.get("side"), "price": wall.get("price"),
                        "wall_passed": True, "evaluated": True,
                        "signal_formed": False, "signal_accepted": False,
                        "historical_level": {"price": raw_level.get("price"),
                                              "type": raw_level.get("type"),
                                              "status": raw_level.get("trading_status"),
                                              "price_position": raw_level.get("price_position"),
                                              "trading_filter_eligible": raw_level.get("trading_filter_eligible")},
                        "conditions": [], "reasons": [reason],
                    })
                    if rejected.get(wall_id) != reason:
                        record_scenario_event("SCENARIO_REJECTED", symbol=symbol,
                                              wall_id=wall_id, wall_side=wall.get("side"),
                                              wall_price=wall.get("price"), reason=reason,
                                              historical_level=raw_level)
                        rejected[wall_id] = reason
                    continue
                if level is None:
                    reason = "no matching historical level within configured wall-distance limit"
                    if rejected.get(wall_id) != reason:
                        record_scenario_event("SCENARIO_REJECTED", symbol=symbol,
                                              wall_id=wall_id, wall_side=wall.get("side"),
                                              wall_price=wall.get("price"), reason=reason)
                        rejected[wall_id] = reason
                    continue
                if geometry is not None and level.get('atr_geometry_id') != geometry.snapshot_id:
                    continue
                if wall_id in scenarios:
                    continue
                exit_rejection = admission_rejection(symbol, geometry)
                if exit_rejection:
                    if rejected.get(wall_id) != exit_rejection:
                        logger.warning('%s false_breakout wall=%s rejected=%s', symbol, wall_id, exit_rejection)
                        rejected[wall_id] = exit_rejection
                    continue
                rejected.pop(wall_id, None)
                try:
                    point_1, point_2 = calculate_false_breakout_points(
                        wall_side=wall["side"], wall_price=wall["price"],
                        tick_size=context.tick_size,
                        point_1_offset_bps=point_1_bps,
                        point_2_distance_bps=point_2_bps,
                    )
                except (ValueError, ArithmeticError):
                    continue
                v3_share_bps = context.settings.false_breakout_v3_adaptive_share_bps
                v2_share_bps = context.settings.false_breakout_v2_share_bps
                cohort = int.from_bytes(hashlib.sha256(wall_id.encode()).digest()[:4], "big") % 10000
                version = (
                    "V3_ADAPTIVE" if cohort < v3_share_bps else
                    "V2" if cohort < v3_share_bps + v2_share_bps else "V1"
                )
                scenario = {
                    "wall_id": wall_id, "wall_side": wall["side"],
                    "wall_price": float(wall["price"]),
                    "wall_size": float(wall.get("current_size", wall.get("initial_size", 0))),
                    "wall_ratio": float(wall.get("wall_ratio", 0)),
                    "level_price": float(level["price"]),
                    "level_type": level["type"], "touch_count": int(level["touch_count"]),
                    "timeframe": level.get("timeframe"),
                    "level_distance_bps": float(level["distance_bps"]),
                    "level_status": level.get("trading_status"),
                    # The adapter stamps the entire Trendln snapshot with this
                    # calculation time. Capture it only for a NEW scenario;
                    # never backfill restored scenarios from a later refresh.
                    "level_detected_at": level.get("current_phase_calculated_at"),
                    "level_phase_touch_count": level.get("phase_touch_count"),
                    "level_price_position": level.get("price_position"),
                    "trading_filter_eligible": level.get("trading_filter_eligible"),
                    "strategy_version": version,
                    "point_1": float(point_1), "point_2": float(point_2),
                    "point_1_offset_bps": float(point_1_bps),
                    "point_2_distance_bps": float(point_2_bps),
                    "atr_geometry": geometry.as_metadata() if geometry is not None else None,
                    "geometry_tick_size": float(context.tick_size) if geometry is not None else None,
                    "take_profit_bps": admission_settings.false_breakout_take_profit_bps,
                    "stop_loss_bps": admission_settings.false_breakout_stop_loss_bps,
                    "observation_timeout_seconds": float(observation_timeout) if observation_timeout else None,
                    "created_at": now.isoformat(), "status": "OBSERVING",
                    "p1_to_entry_timeout_seconds": context.false_breakout_p1_to_entry_timeout_seconds,
                }
                policy = freeze_exit_policy(geometry)
                if policy is not None:
                    scenario['exit_policy'] = policy
                    scenario.update(policy_bps(policy, scenario['point_1']))
                scenarios[wall_id] = scenario
                created_this_update.add(wall_id)
                counters["created"] = counters.get("created", 0) + 1
                logger.info("%s false_breakout scenario=%s version=%s status=OBSERVING", symbol, wall_id, version)
                record_scenario_event("SCENARIO_CREATED", symbol=symbol, scenario=scenario)

        for wall_id, scenario in list(scenarios.items()):
            if any(event.get("event") in {"REMOVED", "CONSUMED"}
                   and _wall_id(symbol, event) == wall_id for event in context.wall_events):
                scenario["wall_lifecycle_ended"] = True
                ended = self._ended_wall_lifecycles.setdefault(symbol, {})
                key = f"{scenario['wall_side']}:{float(scenario['wall_price']):.12g}"
                if ended.get(key, {}).get("wall_id") != wall_id:
                    ended[key] = {"wall_id": wall_id, "ended_at": now.isoformat()}
            status = scenario.get("status")
            trade = trades_by_wall.get(wall_id)
            if self._expire_scenario(symbol, scenario, now,
                                     context.false_breakout_p1_to_entry_timeout_seconds, trade):
                continue
            if status in {"PENDING", "OPEN"} and trade is not None:
                if trade.get("status") == "open" and status != "OPEN":
                    self._set_status(symbol, scenario, "OPEN")
                elif trade.get("status") in {"closed", "cancelled"} and status not in {"COMPLETED", "CANCELLED"}:
                    terminal = "COMPLETED" if trade.get("status") == "closed" else "CANCELLED"
                    scenario["terminal_reason"] = trade.get("close_reason")
                    closed_at = trade.get("closed_at")
                    # Scenario state is persisted as JSON in the same
                    # transaction as the CLOSED/CANCELLED trade.
                    scenario["terminal_at"] = (
                        closed_at.isoformat() if isinstance(closed_at, datetime) else closed_at
                    )
                    self._set_status(symbol, scenario, terminal)
                    if terminal == "CANCELLED":
                        counters["cancelled"] = counters.get("cancelled", 0) + 1
                    else:
                        counters["completed"] = counters.get("completed", 0) + 1
                elif trade.get("status") == "pending" and status == "PENDING":
                    signal = self._pending_signal(context, scenario)
                    if signal is not None:
                        signals.append(signal)
            elif status == "PENDING":
                signal = self._pending_signal(context, scenario)
                if signal is not None:
                    signals.append(signal)
            if status in {"OBSERVING", "POINT_1_REACHED", "POINT_2_REACHED"}:
                timeout = scenario.get("observation_timeout_seconds")
                try:
                    created_at = datetime.fromisoformat(scenario["created_at"])
                    if created_at.tzinfo is None:
                        created_at = created_at.replace(tzinfo=timezone.utc)
                except (KeyError, TypeError, ValueError):
                    created_at, timeout = now, 0
                if timeout is not None and (now - created_at).total_seconds() >= float(timeout):
                    scenario["cancel_reason"] = "OBSERVATION_TIMEOUT"
                    self._set_status(symbol, scenario, "CANCELLED")
                    counters["cancelled"] = counters.get("cancelled", 0) + 1
                    continue
                if context.price_updated and wall_id not in created_this_update:
                    self._advance_scenario(symbol, scenario, previous_price, context.last_price,
                                           first_at=min(utc_timestamp(context.price_event_at), now)
                                           if context.price_event_at is not None else now)
                if self._expire_scenario(symbol, scenario, datetime.now(timezone.utc),
                                         context.false_breakout_p1_to_entry_timeout_seconds, trade):
                    continue
                if scenario.get("status") == "POINT_2_REACHED" and scenario.get("strategy_version") == "V2":
                    self._check_reclaim(symbol, scenario, context)
                if scenario.get("status") == "PENDING":
                    signal = self._pending_signal(context, scenario)
                    if signal is not None:
                        signals.append(signal)
            traces.append({
                "strategy_id": self.strategy_id, "wall_id": wall_id,
                "side": scenario.get("wall_side"), "price": scenario.get("wall_price"),
                "wall_passed": wall_id in stable_by_id or status in {"POINT_1_REACHED", "POINT_2_REACHED", "PENDING", "OPEN"},
                "evaluated": True, "signal_formed": scenario.get("status") == "PENDING",
                "signal_accepted": scenario.get("status") == "PENDING",
                "false_breakout_phase": scenario.get("status"),
                "strategy_version": scenario.get("strategy_version", "V1"),
                "historical_level": {
                    "price": scenario.get("level_price"), "type": scenario.get("level_type"),
                    "touch_count": scenario.get("touch_count"), "timeframe": scenario.get("timeframe"),
                    "distance_bps": scenario.get("level_distance_bps"),
                },
                "point_1": scenario.get("point_1"), "point_2": scenario.get("point_2"),
                "conditions": [], "reasons": [],
            })
        if context.price_updated:
            self._previous_prices[symbol] = float(context.last_price)
        self._prune_terminal(symbol, stable_by_id)
        self._active_rejections[symbol] = {
            key: value for key, value in rejected.items() if key in stable_by_id
        }
        return signals, traces

    def diagnostics(self, symbol: str, trades: tuple[dict, ...] = ()) -> dict:
        scenarios = self._scenarios.get(symbol.upper(), {})
        statuses = [item.get("status") for item in scenarios.values()]
        symbol_trades = [trade for trade in trades if trade.get("symbol", "").upper() == symbol.upper()
                         and trade.get("strategy_id") == self.strategy_id]
        return {
            "observing": sum(status == "OBSERVING" for status in statuses),
            "point_1_reached": sum(status == "POINT_1_REACHED" for status in statuses),
            "point_2_reached": sum(status == "POINT_2_REACHED" for status in statuses),
            "pending": sum(trade.get("status") == "pending" for trade in symbol_trades),
            "open": sum(trade.get("status") == "open" for trade in symbol_trades),
            "cancelled_scenarios": self._counters.get(symbol.upper(), {}).get("cancelled", 0),
            "completed_scenarios": self._counters.get(symbol.upper(), {}).get("completed", 0),
        }

    def _advance_scenario(self, symbol, scenario, previous_price, price, *, first_at=None):
        if previous_price is None:
            return
        p1, p2 = float(scenario["point_1"]), float(scenario["point_2"])
        side = scenario["wall_side"]
        if scenario["status"] == "OBSERVING":
            crossed = (previous_price < p1 <= price) if side == "sell" else (previous_price > p1 >= price)
            if crossed:
                scenario.setdefault("point_1_reached_at", (first_at or datetime.now(timezone.utc)).isoformat())
                scenario.setdefault("p1_to_entry_deadline_at", p1_deadline(
                    scenario, scenario.get("p1_to_entry_timeout_seconds", DEFAULT_P1_TO_ENTRY_TIMEOUT_SECONDS)).isoformat())
                self._set_status(symbol, scenario, "POINT_1_REACHED")
        elif scenario["status"] == "POINT_1_REACHED":
            crossed = (previous_price < p2 <= price) if side == "sell" else (previous_price > p2 >= price)
            if crossed:
                if scenario.get("strategy_version") == "V2":
                    scenario["point_2_reached_at"] = datetime.now(timezone.utc).isoformat()
                    scenario["point_2_confirmation_reason"] = "Point 2 crossed; awaiting closed-candle reclaim"
                    scenario["reclaim_checked_candles"] = []
                    self._set_status(symbol, scenario, "POINT_2_REACHED")
                else:
                    scenario["point_2_reached_at"] = datetime.now(timezone.utc).isoformat()
                    scenario["point_2_confirmation_reason"] = "Point 2 crossed (V1)"
                    self._set_status(symbol, scenario, "PENDING")

    def _check_reclaim(self, symbol, scenario, context):
        """V2 confirms a closed-candle reclaim of the captured active level."""
        try:
            after = datetime.fromisoformat(scenario["point_2_reached_at"])
        except (KeyError, TypeError, ValueError):
            return
        if after.tzinfo is None:
            after = after.replace(tzinfo=timezone.utc)
        threshold = float(context.settings.historical_level_break_confirm_bps)
        level_price = float(scenario["level_price"])
        side = scenario["wall_side"]
        counted = set(scenario.get("reclaim_checked_candles", []))
        eligible = []
        for candle in context.closed_candles:
            stamp = candle.get("start_time")
            if isinstance(stamp, str):
                try:
                    stamp = datetime.fromisoformat(stamp)
                except ValueError:
                    continue
            if not isinstance(stamp, datetime):
                continue
            if stamp.tzinfo is None:
                stamp = stamp.replace(tzinfo=timezone.utc)
            key = stamp.isoformat()
            if stamp > after and key not in counted:
                eligible.append((stamp, key, float(candle["close"])))
        eligible.sort()
        for _, key, close in eligible:
            counted.add(key)
            beyond = (close <= level_price * (1 - threshold / 10000)) if side == "sell" else (close >= level_price * (1 + threshold / 10000))
            if not beyond:
                scenario["reclaim_consecutive_candles"] = 0
                scenario["reclaim_checked_candles"] = sorted(counted)[-10:]
                continue
            scenario["reclaim_consecutive_candles"] = int(scenario.get("reclaim_consecutive_candles", 0)) + 1
            scenario["reclaim_checked_candles"] = sorted(counted)[-10:]
            if scenario["reclaim_consecutive_candles"] >= context.settings.false_breakout_v2_reclaim_candles:
                scenario["reclaim_confirmed_at"] = key
                scenario["reclaim_close"] = close
                scenario["reclaim_reason"] = f"{scenario['reclaim_consecutive_candles']} закр. свечи за уровнем ({threshold:g} б.п.)"
                self._set_status(symbol, scenario, "PENDING")
                return

    def _pending_signal(self, context, scenario):
        if self._expire_scenario(context.symbol.upper(), scenario, datetime.now(timezone.utc),
                                 context.false_breakout_p1_to_entry_timeout_seconds):
            return None
        if scenario.get("status") != "PENDING":
            return None
        if not context.tick_size:
            return None
        frozen = scenario.get('atr_geometry')
        if frozen is not None:
            try:
                applied = dict(ATRGeometry.from_metadata(frozen).applied_parameters)
            except ATRGeometryError:
                return None  # Corrupt persisted geometry must not fall back to live bps.
        else:
            applied = {}
        tick_size = scenario.get('geometry_tick_size') if frozen is not None else context.tick_size
        # A legacy PENDING already contains the exact TP/SL in its trade row.
        prior = next((t for t in context.trade_states if t.get('wall_id') == scenario['wall_id']
                      and t.get('strategy_id') == self.strategy_id), {})
        side = "short" if scenario["wall_side"] == "sell" else "long"
        entry = float(scenario["point_1"])
        tp_bps = (
            applied.get('false_breakout_take_profit_bps')
            or scenario.get('take_profit_bps') or prior.get('take_profit_bps')
            or context.settings.false_breakout_take_profit_bps
            or context.settings.take_profit_bps
            or context.default_take_profit_bps
        )
        sl_bps = (
            applied.get('false_breakout_stop_loss_bps')
            or scenario.get('stop_loss_bps') or prior.get('stop_loss_bps')
            or context.settings.false_breakout_stop_loss_bps
            or context.settings.stop_loss_bps
            or context.default_stop_loss_bps
        )
        adaptive = None
        if scenario.get("strategy_version") == "V3_ADAPTIVE":
            adaptive = plan_adaptive_exit(
                side=side, entry_price=entry, base_tp_bps=float(tp_bps),
                stop_loss_bps=float(sl_bps), tick_size=float(context.tick_size),
                historical_levels=context.historical_levels,
                closed_candles=context.closed_candles, settings=context.settings,
            )
            if not adaptive["accepted"]:
                scenario["cancel_reason"] = "ADAPTIVE_MIN_SPACE"
                scenario["adaptive_exit_decision"] = adaptive
                self._set_status(context.symbol.upper(), scenario, "CANCELLED")
                counters = self._counters.setdefault(context.symbol.upper(), {"created": 0, "cancelled": 0, "completed": 0})
                counters["cancelled"] = counters.get("cancelled", 0) + 1
                return None
            tp_bps = adaptive["take_profit_bps"]
        try:
            policy = scenario_policy(scenario, ATRGeometry.from_metadata(frozen) if frozen else None)
            if policy is not None:
                bps = policy_bps(policy, entry)
                tp_bps, sl_bps = bps['take_profit_bps'], bps['stop_loss_bps']
                levels = policy_levels(policy, side=side, entry_price=entry, tick_size=tick_size)
            else:
                levels = calculate_levels_from_entry(
                    side=side, entry_price=entry, tick_size=tick_size,
                    take_profit_bps=tp_bps, stop_loss_bps=sl_bps,
                )
        except (KeyError, TypeError, ValueError, ArithmeticError) as error:
            logger.warning('%s false_breakout exit plan rejected: %s', context.symbol, error)
            return None
        trigger = "cross_down" if scenario["wall_side"] == "sell" else "cross_up"
        return TradeSignal(
            strategy_id=self.strategy_id, symbol=context.symbol,
            wall_side=scenario["wall_side"], wall_price=float(scenario["wall_price"]),
            wall_id=scenario["wall_id"], wall_size=float(scenario["wall_size"]),
            wall_ratio=float(scenario["wall_ratio"]), side=side,
            entry_price=float(levels["entry_price"]),
            stop_loss=float(levels["stop_loss"]), take_profit=float(levels["take_profit"]),
            entry_mode="cross", entry_trigger_direction=trigger,
            level_policy_strategy_id=self.strategy_id,
            take_profit_bps=float(tp_bps), stop_loss_bps=float(sl_bps),
            false_breakout_phase="PENDING",
            tick_size=float(tick_size),
            strategy_metadata={
                "strategy_version": scenario.get("strategy_version", "V1"),
                "exit_strategy_version": policy.get('strategy_revision', 'legacy_unspecified') if policy else 'legacy_unspecified',
                "adaptive_exit": adaptive,
                "level_status": scenario.get("level_status"),
                "phase_touch_count": scenario.get("level_phase_touch_count"),
                "level_price_position": scenario.get("level_price_position"),
                "trading_filter_eligible": scenario.get("trading_filter_eligible"),
                "scenario": deepcopy(scenario),
                "atr_geometry": deepcopy(frozen),
                "events": [{"event": "PENDING_CREATED", "at": datetime.now(timezone.utc).isoformat(), "reason": scenario.get("reclaim_reason", "V1 Point 2 reached")}],
            },
        )

    @staticmethod
    def _set_status(symbol, scenario, status):
        previous = scenario.get("status")
        if previous == status:
            return
        scenario["status"] = status
        scenario["status_changed_at"] = datetime.now(timezone.utc).isoformat()
        logger.info("%s false_breakout scenario=%s status=%s->%s", symbol, scenario.get("wall_id"), previous, status)
        record_scenario_event("SCENARIO_STATUS_CHANGED", symbol=symbol, scenario=scenario,
                             previous_status=previous, new_status=status)

    def _prune_terminal(self, symbol, stable_by_id):
        scenarios = self._scenarios.get(symbol, {})
        for wall_id, scenario in list(scenarios.items()):
            if scenario.get("status") in {"COMPLETED", "CANCELLED"} and wall_id not in stable_by_id:
                if (scenario.get("status") == "CANCELLED"
                        and (scenario.get("point_1_reached_at") or
                             str(scenario.get("cancel_reason", "")).startswith("P1_TO_ENTRY_"))
                        and not scenario.get("wall_lifecycle_ended")):
                    continue
                del scenarios[wall_id]


def nearest_matching_level(
    wall: dict, levels: tuple[dict, ...], maximum_bps: float, *, active_only: bool = False,
):
    expected_type = "SUPPORT" if wall.get("side") == "buy" else "RESISTANCE"
    wall_price = float(wall.get("price") or 0)
    matches = []
    for level in levels:
        if str(level.get("type", "")).upper() != expected_type:
            continue
        try:
            level_price = float(level["price"])
            touches = int(level["touch_count"])
        except (KeyError, TypeError, ValueError):
            continue
        if wall_price <= 0 or level_price <= 0 or touches < 1:
            continue
        if active_only and not _level_passes_active_filter(level, wall.get("side")):
            continue
        distance_bps = abs(wall_price - level_price) / level_price * 10000
        if distance_bps <= maximum_bps:
            matches.append((distance_bps, level_price, level, touches))
    if not matches:
        return None
    matches.sort(key=lambda item: (item[0], item[1]))
    distance, _, level, touches = matches[0]
    return {**level, "distance_bps": distance, "touch_count": touches}


def _level_passes_active_filter(level: dict, wall_side: str | None) -> bool:
    expected_type = "SUPPORT" if wall_side == "buy" else "RESISTANCE"
    expected_position = "BELOW" if wall_side == "buy" else "ABOVE"
    return (
        str(level.get("type", "")).upper() == expected_type
        and level.get("trading_status") == "ACTIVE"
        and level.get("price_position") == expected_position
        and level.get("trading_filter_eligible") is True
    )


def _wall_plan_signals(
    context: StrategyContext, strategy_id: str, *, level_policy: str | None = None,
    combined: bool = False,
) -> tuple[list[TradeSignal], list[dict]]:
    traces = []
    walls = [wall for wall in context.stable_walls if wall.get("event") not in {"REMOVED", "CONSUMED"}]
    eligible: dict[str, dict] = {}
    for wall in walls:
        side = wall.get("side")
        price = float(wall.get("price") or 0)
        age = float(wall.get("age") or 0)
        wall_id = _wall_id(context.symbol, wall)
        trace = {
            "strategy_id": strategy_id, "wall_id": wall_id, "side": side,
            "price": price,
            "notional": float(wall.get("current_size", wall.get("initial_size", 0))),
            "age_seconds": age, "wall_passed": True, "evaluated": True,
            "signal_formed": False, "signal_accepted": False,
            "conditions": [], "reasons": [],
        }
        traces.append(trace)
        raw_level = nearest_matching_level(
            wall, context.historical_levels,
            context.settings.max_wall_level_distance_bps,
        )
        filter_enabled = context.settings.historical_level_active_filter_enabled
        level = nearest_matching_level(
            wall, context.historical_levels,
            context.settings.max_wall_level_distance_bps,
            active_only=filter_enabled,
        ) if filter_enabled else raw_level
        trace["historical_level"] = level
        if filter_enabled:
            trace["historical_level_filter"] = {
                "enabled": True,
                "passed": level is not None,
                "candidate_status": raw_level.get("trading_status") if raw_level else None,
                "candidate_price_position": raw_level.get("price_position") if raw_level else None,
                "reason": (
                    "ACTIVE-уровень правильного исторического типа и положения найден."
                    if level is not None else
                    (raw_level.get("trading_status_reason") or "Нет уровня нужного исторического типа в допустимой дистанции.")
                    if raw_level is not None else
                    "Нет уровня нужного исторического типа в допустимой дистанции."
                ),
            }
        level_ok = level is not None
        if not level_ok:
            if filter_enabled and raw_level is not None:
                trace["reasons"].append(
                    "Исторический уровень исключён активным фильтром: "
                    + str(raw_level.get("trading_status_reason") or raw_level.get("trading_status") or "нет подтверждения")
                )
            else:
                trace["reasons"].append("Нет подходящего исторического уровня нужного типа в допустимой дистанции.")
        else:
            trace["conditions"].append({
                "condition": "historical_level_distance_bps", "passed": True,
                "actual_bps": level["distance_bps"],
                "threshold_bps": context.settings.max_wall_level_distance_bps,
                "level_price": level["price"], "level_type": level["type"],
                "touch_count": level["touch_count"],
                "timeframe": level.get("timeframe"),
            })
        minimum_age = max(40.0, context.settings.min_wall_age_seconds)
        age_ok = age >= minimum_age
        side_ok = (side == "buy" and price < context.last_price) or (
            side == "sell" and price > context.last_price
        )
        distance_bps = abs(context.last_price - price) / context.last_price * 10000
        distance_ok = distance_bps <= context.settings.max_wall_distance_bps
        trace["conditions"].extend((
            {"condition": "historical_level_match", "passed": level_ok},
            {"condition": "stable_wall_age", "passed": age_ok,
             "actual_seconds": age, "threshold_seconds": minimum_age},
            {"condition": "wall_on_valid_side_of_price", "passed": side_ok,
             "actual_wall_price": price, "current_price": context.last_price},
            {"condition": "max_wall_distance_bps", "passed": distance_ok,
             "actual_bps": distance_bps,
             "threshold_bps": context.settings.max_wall_distance_bps},
        ))
        policy = level_policy or strategy_id
        if combined and level is not None:
            policy = BOUNCE_STRATEGY_ID if level["touch_count"] < 2 else BREAKOUT_STRATEGY_ID
            trace["combined_choice"] = policy
        touches_ok = level is not None and (
            level["touch_count"] < 2 if policy == BOUNCE_STRATEGY_ID
            else level["touch_count"] >= 2
        )
        trace["conditions"].append({
            "condition": "historical_touch_count", "passed": touches_ok,
            "actual": level["touch_count"] if level else None,
            "rule": "<2" if policy == BOUNCE_STRATEGY_ID else ">=2",
        })
        if not level_ok:
            continue
        if not touches_ok:
            trace["reasons"].append(
                f"Уровень имеет {level['touch_count']} касаний; правило {strategy_id} не выполнено."
            )
        elif not age_ok:
            trace["reasons"].append("Стена ещё не достигла минимального стабильного возраста.")
        elif not side_ok:
            trace["reasons"].append("BID должен быть ниже цены, ASK — выше цены.")
        elif not distance_ok:
            trace["reasons"].append("Стена находится дальше допустимой дистанции поиска.")
        else:
            eligible[wall_id] = wall

    signals = []
    for wall_id, wall in eligible.items():
        side = wall["side"]
        trace = next(row for row in traces if row["wall_id"] == wall_id)
        policy = trace.get("combined_choice") if combined else (level_policy or strategy_id)
        trade_side = (
            "long" if (policy == BOUNCE_STRATEGY_ID and side == "buy")
            or (policy == BREAKOUT_STRATEGY_ID and side == "sell")
            else "short"
        )
        trigger = "cross_down" if side == "buy" else "cross_up"
        trace["signal_formed"] = True
        trace["signal_accepted"] = True
        trace["reasons"].append("Подходящая стабильная стена выбрана; создан план ожидания Entry.")
        signals.append(TradeSignal(
            strategy_id=strategy_id, symbol=context.symbol, wall_side=side,
            wall_price=float(wall["price"]), wall_id=wall_id,
            wall_size=float(wall.get("current_size", wall.get("initial_size", 0))),
            wall_ratio=float(wall.get("wall_ratio", 0)), side=trade_side,
            entry_mode="cross", entry_trigger_direction=trigger,
            level_policy_strategy_id=policy,
        ))
    return signals, traces


def build_strategy_registry() -> StrategyRegistry:
    """Build the strategies available to the application at runtime.

    Register newly implemented strategies here. Per-pair activation remains
    controlled by persisted settings and the Telegram admin panel.
    """
    registry = StrategyRegistry()
    registry.register(StableWallStrategy())
    registry.register(BounceStrategy())
    registry.register(BreakoutStrategy())
    registry.register(FalseBreakoutStrategy())
    registry.register(CombinedStrategy())
    return registry

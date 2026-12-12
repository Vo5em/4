import asyncio
import json
import itertools
import logging
from collections import deque
from dataclasses import dataclass
from datetime import datetime, timezone
from math import isfinite
from time import monotonic, time

import aiohttp

from .engine import EngineMode, MARKET_PRICE_SOURCE, TradingEngine
from .historical_levels import fetch_historical_level_snapshot
from .atr_geometry import ATRGeometryError, BAR_MS
from .orderbook import LocalOrderBook
from .scanner import diagnose_wall_levels, find_nearby_levels, find_walls
from .settings import PairSettings
from .trade_flow import TradeFlow
from .wall_tracker import WallTracker, log_stable_wall_transition, wall_lifecycle_id


BYBIT_WS_URL = "wss://stream.bybit.com/v5/public/linear"
# `orderbook.full` requires the matching full-depth REST stream; the regular
# `/orderbook` endpoint's `u` belongs to the 1000-level orderbook feed.
BYBIT_REST_URL = "https://api.bybit.com/v5/market/full_orderbook"
BYBIT_INSTRUMENTS_URL = "https://api.bybit.com/v5/market/instruments-info"
DEFAULT_SYMBOL = "BTCUSDT"
CATEGORY = "linear"
logger = logging.getLogger(__name__)
_last_snapshot_log_at: dict[str, float] = {}
_connection_generations = itertools.count(1)


@dataclass(frozen=True)
class PriceTick:
    price: float
    event_time_ms: int
    message_time_ms: int
    sequence: int | None
    trade_id: str
    received_monotonic: float
    received_at: datetime
    delivery_lag_ms: float


class TradeEventCursor:
    """Reject replayed or out-of-order Bybit publicTrade updates."""

    def __init__(self) -> None:
        self.last_order: tuple[int, int] | None = None
        self._seen_ids: set[str] = set()
        self._seen_order: deque[str] = deque()
        self.latest: PriceTick | None = None

    def accept(self, tick: PriceTick) -> bool:
        if tick.trade_id in self._seen_ids:
            return False
        order = (tick.event_time_ms, tick.sequence or 0)
        if self.last_order is not None and order < self.last_order:
            return False
        self._seen_ids.add(tick.trade_id)
        self._seen_order.append(tick.trade_id)
        if len(self._seen_order) > 4096:
            self._seen_ids.discard(self._seen_order.popleft())
        if self.last_order is None or order > self.last_order:
            self.last_order = order
        self.latest = tick
        return True


class TickerPriceCursor:
    """Keep the newest Bybit ticker Last Price across delta messages/reconnects."""

    def __init__(self) -> None:
        self.last_order: tuple[int, int] | None = None
        self.last_price: float | None = None

    def update(self, payload: dict) -> tuple[float | None, bool, int, int] | None:
        data = payload.get("data") or {}
        if isinstance(data, list):
            if not data:
                return None
            data = data[0]
        if not isinstance(data, dict):
            return None
        now_ms = int(time() * 1000)
        message_time_ms = int(payload.get("ts") or now_ms)
        cross_sequence = int(payload.get("cs") or 0)
        order = (message_time_ms, cross_sequence)
        if self.last_order is not None and order <= self.last_order:
            return None
        if "lastPrice" in data:
            price = float(data["lastPrice"])
            changed = self.last_price is None or price != self.last_price
            self.last_price = price
        else:
            price = self.last_price
            changed = False
        self.last_order = order
        if price is None:
            return None
        return price, changed, message_time_ms, cross_sequence


def _delivery_lag_ms(engine: TradingEngine, symbol: str, channel: str,
                     exchange_timestamp_ms: int, received_at_ms: int) -> float:
    """Estimate queue/network delay relative to the best observed clock offset."""
    offsets = getattr(engine, "exchange_clock_offsets_ms", None)
    if offsets is None:
        offsets = {}
        engine.exchange_clock_offsets_ms = offsets
    received_monotonic = monotonic()
    previous_clock = getattr(engine, "exchange_clock_observation", None)
    if previous_clock is not None:
        previous_wall_ms, previous_monotonic = previous_clock
        wall_elapsed_ms = received_at_ms - previous_wall_ms
        monotonic_elapsed_ms = (received_monotonic - previous_monotonic) * 1000
        # A wall-clock step invalidates all wall-vs-exchange offset baselines.
        # Without this reset a forward NTP/manual clock correction permanently
        # makes every future event appear delayed despite fresh monotonic age.
        if abs(wall_elapsed_ms - monotonic_elapsed_ms) > 250:
            offsets.clear()
            logger.warning(
                "%s local wall-clock step detected; recalibrating exchange timestamp offsets",
                symbol.upper(),
            )
    engine.exchange_clock_observation = (received_at_ms, received_monotonic)
    key = (symbol.upper(), channel)
    offset = received_at_ms - exchange_timestamp_ms
    baseline = offsets.get(key)
    if baseline is None or offset < baseline:
        offsets[key] = offset
        baseline = offset
    return max(0.0, float(offset - baseline))


def _receive_book_delta(payload: dict) -> dict:
    received_monotonic = monotonic()
    received_at_ms = int(time() * 1000)
    delta = dict(payload["data"])
    delta["_message_ts"] = int(payload.get("ts") or received_at_ms)
    delta["_cts"] = payload.get("cts")
    delta["_received_monotonic"] = received_monotonic
    delta["_received_at"] = datetime.fromtimestamp(
        received_at_ms / 1000, tz=timezone.utc
    )
    return delta


async def get_orderbook_snapshot(symbol: str) -> dict:
    params = {"category": CATEGORY, "symbol": symbol}
    timeout = aiohttp.ClientTimeout(total=10)
    async with aiohttp.ClientSession(timeout=timeout) as session:
        async with session.get(BYBIT_REST_URL, params=params) as response:
            response.raise_for_status()
            data = await response.json()
    if data.get("retCode") != 0:
        raise RuntimeError(f"Bybit REST returned retCode={data.get('retCode')}")
    return data["result"]


async def get_instrument_tick_size(symbol: str) -> float:
    """Fetch and validate the public Bybit V5 linear price tick size."""
    params = {"category": CATEGORY, "symbol": symbol.upper()}
    timeout = aiohttp.ClientTimeout(total=10)
    async with aiohttp.ClientSession(timeout=timeout) as session:
        async with session.get(BYBIT_INSTRUMENTS_URL, params=params) as response:
            response.raise_for_status()
            data = await response.json()
    if data.get("retCode") != 0:
        raise RuntimeError(f"Bybit instruments-info returned retCode={data.get('retCode')}")
    instruments = (data.get("result") or {}).get("list") or []
    instrument = next(
        (row for row in instruments if str(row.get("symbol", "")).upper() == symbol.upper()),
        None,
    )
    if instrument is None:
        raise RuntimeError(f"Bybit did not return linear instrument {symbol.upper()}")
    try:
        tick = float(instrument["priceFilter"]["tickSize"])
    except (KeyError, TypeError, ValueError) as error:
        raise RuntimeError(f"Bybit returned invalid tickSize for {symbol.upper()}") from error
    if not isfinite(tick) or tick <= 0:
        raise RuntimeError(f"Bybit returned invalid tickSize for {symbol.upper()}")
    return tick


def _check_subscription(payload: dict) -> None:
    if payload.get("op") == "subscribe" and payload.get("success") is False:
        raise RuntimeError("Bybit rejected the WebSocket subscription")


class SnapshotRetryRequired(RuntimeError):
    """The REST snapshot and buffered full-depth updates do not yet align."""


class OrderbookDeltaBuffer:
    """One WebSocket connection's delta generation and continuity cursor."""

    def __init__(self, generation: int) -> None:
        self.generation = generation
        self.updates: list[dict] = []
        self.last_u: int | None = None
        self.last_seq: int | None = None

    def __bool__(self) -> bool:
        return bool(self.updates)

    def __len__(self) -> int:
        return len(self.updates)

    def __getitem__(self, index):
        return self.updates[index]

    def __iter__(self):
        return iter(self.updates)

    def discard_included_by_snapshot(self, snapshot_seq: int) -> int:
        """Discard deltas already covered by REST, retaining the u cursor."""
        count = 0
        while self.updates and self.updates[0]["seq"] < snapshot_seq:
            self.updates.pop(0)
            count += 1
        return count


def find_first_delta_after_snapshot(snapshot: dict, buffer: list[dict]) -> int | None:
    """Find the matching Bybit update; seq is ordered but not consecutive."""
    updates = buffer.updates if isinstance(buffer, OrderbookDeltaBuffer) else buffer
    if updates and snapshot["seq"] < updates[0]["seq"]:
        raise SnapshotRetryRequired("REST snapshot is older than the first buffered delta")
    for index, delta in enumerate(updates):
        if delta["seq"] < snapshot["seq"]:
            continue
        if delta["seq"] == snapshot["seq"]:
            if delta["u"] != snapshot["u"]:
                raise SnapshotRetryRequired(
                    "Snapshot and WebSocket delta disagree at the same seq"
                )
            return index + 1
        raise SnapshotRetryRequired(
            "Buffered deltas passed the snapshot without a matching seq"
        )
    return None


def discard_deltas_included_by_snapshot(snapshot: dict, buffer) -> int:
    """Drop old deltas while preserving the connection's continuity cursor."""
    if isinstance(buffer, OrderbookDeltaBuffer):
        return buffer.discard_included_by_snapshot(snapshot["seq"])
    first_not_included = next(
        (index for index, delta in enumerate(buffer) if delta["seq"] >= snapshot["seq"]),
        len(buffer),
    )
    del buffer[:first_not_included]
    return first_not_included


def buffer_orderbook_delta(
    buffer, delta: dict, counters: dict | None = None
) -> str:
    """Keep a contiguous Bybit `u` segment, dropping stale `seq` updates.

    Returns ``appended``, ``ignored`` or ``reset``. Bybit's `seq` is a
    cross-sequence and may skip values; only `u` must be consecutive.
    """
    updates = buffer.updates if isinstance(buffer, OrderbookDeltaBuffer) else buffer
    previous_seq = (
        buffer.last_seq if isinstance(buffer, OrderbookDeltaBuffer)
        else updates[-1]["seq"] if updates else None
    )
    previous_u = (
        buffer.last_u if isinstance(buffer, OrderbookDeltaBuffer)
        else updates[-1]["u"] if updates else None
    )
    if previous_seq is not None and delta["seq"] < previous_seq:
        if counters is not None:
            counters["discarded"] += 1
        return "ignored"
    if delta["u"] == 1:
        if counters is not None:
            counters["discarded"] += len(updates)
            counters["resets"] += 1
            counters["accepted"] += 1
        updates.clear()
        updates.append(delta)
        if isinstance(buffer, OrderbookDeltaBuffer):
            buffer.last_u, buffer.last_seq = delta["u"], delta["seq"]
        return "reset"
    if previous_u is not None:
        if delta["u"] <= previous_u:
            if counters is not None:
                counters["discarded"] += 1
            return "ignored"
        if delta["u"] != previous_u + 1:
            if counters is not None:
                counters["discarded"] += len(updates)
                counters["resets"] += 1
                counters["accepted"] += 1
            updates.clear()
            updates.append(delta)
            if isinstance(buffer, OrderbookDeltaBuffer):
                buffer.last_u, buffer.last_seq = delta["u"], delta["seq"]
            return "reset"
    updates.append(delta)
    if isinstance(buffer, OrderbookDeltaBuffer):
        buffer.last_u, buffer.last_seq = delta["u"], delta["seq"]
    if counters is not None:
        counters["accepted"] += 1
    return "appended"


def apply_orderbook_delta(orderbook: LocalOrderBook, delta: dict) -> None:
    """Apply the next full-depth update, ignoring stale data and rejecting gaps."""
    if delta["u"] == 1:
        orderbook.invalidate()
        raise RuntimeError("Orderbook update ID reset; resynchronization required")
    if delta["seq"] < orderbook.sequence or delta["u"] < orderbook.update_id:
        return
    if delta["u"] == orderbook.update_id:
        return
    if delta["u"] != orderbook.update_id + 1:
        orderbook.invalidate()
        raise RuntimeError("Orderbook update ID gap; resynchronization required")
    orderbook.apply_delta(delta)


def build_synchronized_orderbook(snapshot: dict, buffered_deltas: list[dict]):
    """Build a local book only when REST and buffered WS updates align."""
    discard_deltas_included_by_snapshot(snapshot, buffered_deltas)
    first_index = find_first_delta_after_snapshot(snapshot, buffered_deltas)
    if first_index is None:
        raise SnapshotRetryRequired("WebSocket stream has not reached the REST snapshot")
    orderbook = LocalOrderBook()
    orderbook.load_snapshot(snapshot)
    for delta in buffered_deltas[first_index:]:
        apply_orderbook_delta(orderbook, delta)
    if not orderbook.synchronized:
        raise RuntimeError("Orderbook lost synchronization while applying buffered deltas")
    return orderbook, first_index


def _update_flow(
    trade_flow: TradeFlow,
    payload: dict,
    cursor: TradeEventCursor | None = None,
    engine: TradingEngine | None = None,
    symbol: str | None = None,
) -> float | None:
    last_price = None
    received_monotonic = monotonic()
    received_at_ms = int(time() * 1000)
    received_at = datetime.fromtimestamp(received_at_ms / 1000, tz=timezone.utc)
    message_time_ms = int(payload.get("ts") or received_at_ms)
    for trade in payload.get("data", []):
        price = float(trade["p"])
        if cursor is not None:
            event_time_ms = int(trade["T"])
            sequence = int(trade["seq"]) if trade.get("seq") is not None else None
            trade_id = str(trade["i"])
            delivery_lag = (
                _delivery_lag_ms(engine, symbol, "publicTrade", message_time_ms, received_at_ms)
                if engine is not None and symbol is not None else 0.0
            )
            tick = PriceTick(
                price=price,
                event_time_ms=event_time_ms,
                message_time_ms=message_time_ms,
                sequence=sequence,
                trade_id=trade_id,
                received_monotonic=received_monotonic,
                received_at=received_at,
                delivery_lag_ms=delivery_lag,
            )
            if not cursor.accept(tick):
                continue
        last_price = price
        trade_flow.add_trade(
            price=last_price,
            quantity=float(trade["v"]),
            side=trade["S"],
        )
    return last_price


def _update_ticker_price(
    payload: dict,
    cursor: TickerPriceCursor,
    engine: TradingEngine,
    symbol: str,
    connection_generation: int = 1,
) -> tuple[float | None, bool, bool]:
    update = cursor.update(payload)
    if update is None:
        return cursor.last_price, False, False
    price, changed, message_time_ms, sequence = update
    received_monotonic = monotonic()
    received_at_ms = int(time() * 1000)
    received_at = datetime.fromtimestamp(received_at_ms / 1000, tz=timezone.utc)
    engine.record_price_market_data(
        symbol,
        event_time_ms=message_time_ms,
        message_time_ms=message_time_ms,
        sequence=sequence,
        trade_id=f"ticker:{symbol.upper()}:{message_time_ms}:{sequence}",
        received_monotonic=received_monotonic,
        received_at=received_at,
        delivery_lag_ms=_delivery_lag_ms(
            engine, symbol, "tickers", message_time_ms, received_at_ms
        ),
        value_updated_at_ms=message_time_ms if changed else None,
        value_updated_monotonic=received_monotonic if changed else None,
        price_value=price,
        source=MARKET_PRICE_SOURCE,
        connection_generation=connection_generation,
    )
    return price, changed, True


def analyze_synced_orderbook(
    orderbook: LocalOrderBook,
    last_price: float,
    flow: dict,
    pair_settings: PairSettings,
    wall_tracker: WallTracker,
    *,
    connection_generation: int | None = None,
    active_pending_wall_ids: set[str] | None = None,
    atr_required: bool = False,
    atr_geometry=None,
) -> dict:
    """Run wall scanning only against a successfully synchronized local book."""
    if not orderbook.synchronized:
        raise RuntimeError("Cannot analyze an unsynchronized orderbook")
    geometry_id = None
    atr_error = None
    if atr_required:
        try:
            if atr_geometry is None:
                raise ATRGeometryError('No valid current ATR snapshot')
            atr_geometry.require_current(datetime.now(timezone.utc))
            pair_settings = atr_geometry.settings(pair_settings)
            geometry_id = atr_geometry.snapshot_id
        except ATRGeometryError as error:
            atr_error = str(error)
    nearby = [] if atr_error else find_nearby_levels(
        orderbook, last_price, pair_settings.max_wall_distance_bps)
    filter_counts = {}
    candidates = None if atr_error else find_walls(
        nearby,
        flow,
        min_wall_ratio=pair_settings.min_wall_ratio,
        min_wall_notional=pair_settings.min_wall_notional_usdt,
        diagnostics=filter_counts,
    )
    scanner_diagnostics = diagnose_wall_levels(
        nearby,
        min_wall_notional=pair_settings.min_wall_notional_usdt,
        min_wall_ratio=pair_settings.min_wall_ratio,
    )
    if atr_required and not atr_error:
        try:
            # A large synchronous scan can straddle the candle boundary.
            # Its old-geometry result must become unknown, not a reset/credit.
            atr_geometry.require_current(datetime.now(timezone.utc))
        except ATRGeometryError as error:
            atr_error = str(error)
            geometry_id = None
            candidates = None
            nearby = []
            scanner_diagnostics = {}
            filter_counts.clear()
    continuity_candidates = None
    previous_criteria = wall_tracker.qualification_context
    if (atr_error and previous_criteria is not None
            and previous_criteria.get('connection_generation') == connection_generation):
        # Evidence about the OLD predicates only. Never publish these as new
        # Scanner candidates or use them to credit time while ATR is unknown.
        previous_nearby = find_nearby_levels(
            orderbook, last_price, previous_criteria['max_wall_distance_bps'])
        continuity_candidates = find_walls(
            previous_nearby, flow, min_wall_ratio=previous_criteria['min_wall_ratio'],
            min_wall_notional=previous_criteria['min_wall_notional_usdt'])
    valid_for = None
    if atr_required and not atr_error:
        valid_for = max(0.0, (datetime.fromisoformat(atr_geometry.candle_end).timestamp()
                            + BAR_MS/1000 - datetime.now(timezone.utc).timestamp()))
    wall_events = wall_tracker.update(
        candidates, orderbook, flow,
        continuity_candidates=continuity_candidates,
        diagnostic_context={
            "atr_geometry_id": geometry_id,
            "qualification_valid_for_seconds": valid_for,
            "symbol": pair_settings.symbol,
            "connection_generation": connection_generation,
            "last_price": last_price,
            "min_wall_ratio": pair_settings.min_wall_ratio,
            "min_wall_notional_usdt": pair_settings.min_wall_notional_usdt,
            "max_wall_distance_bps": pair_settings.max_wall_distance_bps,
            "side_medians": scanner_diagnostics.get("side_medians", {}),
            "active_pending_wall_ids": active_pending_wall_ids,
        },
    )
    stable_walls = wall_tracker.get_nearest_stable_walls(last_price)
    if atr_required:
        stable_walls = tuple({**wall, 'atr_geometry_id': geometry_id} for wall in stable_walls) if not atr_error else ()
    observed_at = monotonic()
    tracked_walls = []
    for wall in wall_tracker.walls.values():
        current_notional = float(wall.get("current_size", 0.0))
        initial_notional = float(wall.get("initial_size", current_notional))
        age_seconds = wall_tracker.qualification_age(wall, observed_at)
        stability_seconds = max(40.0, pair_settings.min_wall_age_seconds)
        tracked_walls.append({
            "wall_id": (
                f"{pair_settings.symbol.upper()}:{wall['side']}:{float(wall['price']):.12g}:"
                f"{wall.get('first_seen_at', wall.get('first_seen', 'unknown'))}"
            ),
            "side": wall["side"],
            "price": float(wall["price"]),
            "notional": current_notional,
            "initial_notional": initial_notional,
            "change_notional": current_notional - initial_notional,
            "distance_bps": abs(float(wall["price"]) - last_price) / last_price * 10000,
            "age_seconds": age_seconds,
            "stability_seconds": stability_seconds,
            "progress_percent": min(100.0, age_seconds / stability_seconds * 100),
            "status": ('QUALIFICATION_PAUSED' if wall.get('qualification_state') == 'unknown'
                       else str(wall["status"]).upper() if wall.get("qualifies", True) else "BELOW_FILTER"),
            "qualification_state": wall.get('qualification_state', 'verified'),
            "qualifies": bool(wall.get("qualifies", True)),
        })
    return {
        "atr_geometry_id": geometry_id,
        "atr_error": atr_error,
        "qualification_available": not bool(atr_error),
        "applied_scanner_distance_bps": None if atr_error else pair_settings.max_wall_distance_bps,
        "nearby_levels": nearby,
        # Existing scenarios still receive market/price updates. This list is
        # admission output, not negative evidence; qualification_available is
        # false above, and WallTracker receives None rather than [].
        "candidates": candidates if candidates is not None else [],
        "filter_counts": filter_counts,
        "scanner_diagnostics": scanner_diagnostics,
        "wall_events": wall_events,
        "stable_walls": stable_walls,
        "tracked_walls": tracked_walls,
        "qualification_transitions": dict(wall_tracker.qualification_transitions),
    }


def _active_pending_wall_ids(engine: TradingEngine, symbol: str) -> set[str]:
    return {
        str(trade.get("wall_id"))
        for trade in engine.trade_manager.get_pending_trades()
        if str(trade.get("symbol", "")).upper() == symbol.upper()
        and trade.get("wall_id")
    }


def _log_reconnect_stable_resets(
    symbol: str, engine: TradingEngine, pair_settings: PairSettings,
) -> None:
    health = engine.get_market_data_health(symbol)
    pending_ids = _active_pending_wall_ids(engine, symbol)
    for wall in engine.latest_stable_walls.get(symbol.upper(), ()):
        identity = wall_lifecycle_id(
            symbol, wall.get("side"), wall.get("price"), wall.get("first_seen_at")
        )
        log_stable_wall_transition(
            symbol=symbol,
            generation=health.get("connection_generation"),
            wall=wall,
            previous_status="stable",
            new_status="candidate",
            reason="RECONNECT",
            previous_notional=wall.get("current_size"),
            current_notional=None,
            previous_median=wall.get("median_notional"),
            current_median=None,
            previous_ratio=wall.get("wall_ratio"),
            current_ratio=None,
            min_wall_ratio=pair_settings.min_wall_ratio,
            min_wall_notional_usdt=pair_settings.min_wall_notional_usdt,
            previous_distance_bps=wall.get("distance_bps"),
            current_distance_bps=None,
            max_wall_distance_bps=pair_settings.max_wall_distance_bps,
            stable_age_seconds=wall.get("age"),
            active_pending=identity in pending_ids,
            reason_detail="Поток соединения прерван; новый WallTracker начинает непрерывную квалификацию заново.",
        )


def _log_analysis_if_due(
    symbol: str,
    orderbook: LocalOrderBook,
    last_price: float,
    result: dict,
    last_log_at: float,
) -> float:
    now = monotonic()
    if now - last_log_at >= 30:
        rejected = {
            key: value for key, value in result["filter_counts"].items()
            if key not in {"input_levels", "candidates"} and value
        }
        if not result.get('qualification_available', True):
            rejected['qualification_unavailable'] = 1
        elif not result["nearby_levels"]:
            rejected["no_levels_within_search_distance"] = 1
        logger.info(
            "%s wall analysis complete at %s: price=%s depth(bid=%d,ask=%d) "
            "nearby=%d candidates=%d stable=%d rejected=%s",
            symbol,
            datetime.now(timezone.utc).isoformat(timespec="seconds"),
            last_price,
            len(orderbook.bids),
            len(orderbook.asks),
            len(result["nearby_levels"]),
            len(result["candidates"]),
            len(result["stable_walls"]),
            rejected,
        )
        return now
    return last_log_at


def _log_snapshot_if_due(symbol: str, snapshot: dict, buffered_count: int) -> None:
    now = monotonic()
    last = _last_snapshot_log_at.get(symbol, 0.0)
    if now - last < 30:
        return
    logger.info(
        "%s REST orderbook snapshot received at %s: seq=%s u=%s bids=%d asks=%d "
        "buffered=%d",
        symbol,
        datetime.now(timezone.utc).isoformat(timespec="seconds"),
        snapshot.get("seq"),
        snapshot.get("u"),
        len(snapshot.get("b", [])),
        len(snapshot.get("a", [])),
        buffered_count,
    )
    _last_snapshot_log_at[symbol] = now


async def _fetch_snapshot_while_buffering(
    websocket,
    symbol: str,
    trade_flow: TradeFlow,
    buffered_deltas: list[dict],
    sync_counters: dict | None = None,
    trade_cursor: TradeEventCursor | None = None,
    engine: TradingEngine | None = None,
    ticker_cursor: TickerPriceCursor | None = None,
    connection_generation: int = 1,
) -> tuple[dict, float | None]:
    last_price = None
    last_wait_log_at = 0.0
    # Bybit full-depth has no initial WS snapshot. Start the REST request only
    # after the first delta is buffered, so a fast REST response cannot race
    # ahead of the stream and make the first buffered update appear newer.
    while not buffered_deltas:
        try:
            message = await asyncio.wait_for(websocket.recv(), timeout=0.5)
        except asyncio.TimeoutError:
            now = monotonic()
            if now - last_wait_log_at >= 30:
                logger.warning(
                    "%s waiting for the first full-depth WebSocket delta; "
                    "REST snapshot has not been requested",
                    symbol,
                )
                last_wait_log_at = now
            continue
        payload = json.loads(message)
        _check_subscription(payload)
        topic = payload.get("topic")
        if topic == f"orderbook.full.{symbol}":
            buffer_orderbook_delta(
                buffered_deltas, _receive_book_delta(payload), sync_counters
            )
        elif topic == f"publicTrade.{symbol}":
            _update_flow(trade_flow, payload, trade_cursor, engine, symbol)
        elif topic == f"tickers.{symbol}" and ticker_cursor is not None and engine is not None:
            last_price, _, accepted = _update_ticker_price(
                payload, ticker_cursor, engine, symbol, connection_generation
            )
            if not accepted:
                last_price = None

    snapshot_task = asyncio.create_task(get_orderbook_snapshot(symbol))
    logger.debug(
        "%s generation=%s REST snapshot requested after WS delta",
        symbol,
        getattr(buffered_deltas, "generation", "unknown"),
    )
    last_rest_wait_log_at = 0.0
    try:
        while not snapshot_task.done():
            try:
                message = await asyncio.wait_for(websocket.recv(), timeout=0.5)
            except asyncio.TimeoutError:
                now = monotonic()
                if now - last_rest_wait_log_at >= 30:
                    first = buffered_deltas[0] if buffered_deltas else {}
                    logger.warning(
                        "%s waiting for REST snapshot; first buffered update seq=%s u=%s",
                        symbol,
                        first.get("seq"),
                        first.get("u"),
                    )
                    last_rest_wait_log_at = now
                continue
            payload = json.loads(message)
            _check_subscription(payload)
            topic = payload.get("topic")
            if topic == f"orderbook.full.{symbol}":
                buffer_orderbook_delta(
                    buffered_deltas, _receive_book_delta(payload), sync_counters
                )
                if len(buffered_deltas) > 10000:
                    raise RuntimeError("Too many buffered deltas during snapshot sync")
            elif topic == f"publicTrade.{symbol}":
                _update_flow(trade_flow, payload, trade_cursor, engine, symbol)
            elif topic == f"tickers.{symbol}" and ticker_cursor is not None and engine is not None:
                last_price, _, accepted = _update_ticker_price(
                    payload, ticker_cursor, engine, symbol, connection_generation
                )
                if not accepted:
                    last_price = None
        snapshot = await snapshot_task
        _log_snapshot_if_due(symbol, snapshot, len(buffered_deltas))
        return snapshot, last_price
    finally:
        if not snapshot_task.done():
            snapshot_task.cancel()
            await asyncio.gather(snapshot_task, return_exceptions=True)


async def _run_connection(
    symbol: str,
    engine: TradingEngine,
    pair_settings: PairSettings,
) -> None:
    topics = [
        f"orderbook.full.{symbol}", f"publicTrade.{symbol}", f"tickers.{symbol}"
    ]
    trade_flow = TradeFlow(window_seconds=10)
    trade_cursors = getattr(engine, "trade_event_cursors", None)
    if trade_cursors is None:
        trade_cursors = {}
        engine.trade_event_cursors = trade_cursors
    trade_cursor = trade_cursors.setdefault(symbol.upper(), TradeEventCursor())
    ticker_cursors = getattr(engine, "ticker_price_cursors", None)
    if ticker_cursors is None:
        ticker_cursors = {}
        engine.ticker_price_cursors = ticker_cursors
    # A ticker snapshot is sent after each subscription. Start a new cursor per
    # connection so an old price cannot be carried forward by a delta that omits
    # lastPrice before this connection has delivered its snapshot.
    ticker_cursor = TickerPriceCursor()
    ticker_cursors[symbol.upper()] = ticker_cursor
    wall_tracker = WallTracker(
        min_age_seconds=max(40.0, pair_settings.min_wall_age_seconds),
        consumed_ratio=pair_settings.consumed_ratio,
    )
    restore_wall_ids = getattr(
        engine, "get_wall_lifecycle_identities", None
    )
    if restore_wall_ids is not None:
        wall_tracker.seed_lifecycle_identities(restore_wall_ids(symbol))
    last_price = None
    stable_walls = []
    pending_reconciled = False
    sync_counters = {"accepted": 0, "discarded": 0, "resets": 0}
    last_analysis_log_at = 0.0
    last_alignment_warning_at = 0.0
    last_alignment_wait_log_at = 0.0
    buffered_deltas = OrderbookDeltaBuffer(next(_connection_generations))
    engine.mark_orderbook_unsynchronized(symbol, generation=buffered_deltas.generation)

    # Load the runtime transport only when a market worker is actually opened.
    # Keeping pure parser/analysis imports usable also helps isolated tests.
    import websockets

    async with websockets.connect(
        BYBIT_WS_URL,
        ping_interval=20,
        ping_timeout=20,
        close_timeout=5,
    ) as websocket:
        logger.info("%s WebSocket connected", symbol)
        try:
            tick_size = await get_instrument_tick_size(symbol)
        except (aiohttp.ClientError, asyncio.TimeoutError, RuntimeError, ValueError) as error:
            engine.instrument_tick_sizes.pop(symbol.upper(), None)
            logger.warning("%s instrument tick size unavailable; plan creation blocked: %s", symbol, error)
        else:
            engine.instrument_tick_sizes[symbol.upper()] = tick_size
            logger.info("%s Bybit linear instrument tickSize=%s", symbol, tick_size)
        await websocket.send(json.dumps({"op": "subscribe", "args": topics}))
        logger.info("%s WebSocket subscription requested: %s", symbol, ",".join(topics))
        logger.info("%s orderbook buffer generation=%d started", symbol, buffered_deltas.generation)
        snapshot, snapshot_last_price = await _fetch_snapshot_while_buffering(
            websocket, symbol, trade_flow, buffered_deltas, sync_counters,
            trade_cursor, engine, ticker_cursor, buffered_deltas.generation,
        )
        if snapshot_last_price is not None:
            last_price = snapshot_last_price
        while True:
            dropped = discard_deltas_included_by_snapshot(snapshot, buffered_deltas)
            sync_counters["discarded"] += dropped
            try:
                first_index = find_first_delta_after_snapshot(snapshot, buffered_deltas)
            except SnapshotRetryRequired as error:
                # The REST response can lag the earliest buffered update. Keep
                # buffering and request a newer snapshot as prescribed by V5.
                now = monotonic()
                if now - last_alignment_warning_at >= 30:
                    first = buffered_deltas[0] if buffered_deltas else {}
                    logger.warning(
                        "%s generation=%d orderbook alignment retry: %s; snapshot(seq=%s,u=%s), "
                        "first_buffered(seq=%s,u=%s), buffered=%d",
                        symbol,
                        buffered_deltas.generation,
                        error,
                        snapshot.get("seq"),
                        snapshot.get("u"),
                        first.get("seq"),
                        first.get("u"),
                        len(buffered_deltas),
                    )
                    last_alignment_warning_at = now
                snapshot, snapshot_last_price = await _fetch_snapshot_while_buffering(
                    websocket, symbol, trade_flow, buffered_deltas, sync_counters,
                    trade_cursor, engine, ticker_cursor, buffered_deltas.generation,
                )
                if snapshot_last_price is not None:
                    last_price = snapshot_last_price
                continue
            if first_index is not None:
                break
            try:
                message = await asyncio.wait_for(websocket.recv(), timeout=0.5)
            except asyncio.TimeoutError:
                now = monotonic()
                if now - last_alignment_wait_log_at >= 30:
                    latest = buffered_deltas[-1] if buffered_deltas else {}
                    logger.warning(
                        "%s waiting for a WS update aligned with REST snapshot "
                        "seq=%s u=%s; latest buffered seq=%s u=%s",
                        symbol,
                        snapshot.get("seq"),
                        snapshot.get("u"),
                        latest.get("seq"),
                        latest.get("u"),
                    )
                    last_alignment_wait_log_at = now
                continue
            payload = json.loads(message)
            _check_subscription(payload)
            topic = payload.get("topic")
            if topic == f"publicTrade.{symbol}":
                _update_flow(trade_flow, payload, trade_cursor, engine, symbol)
            elif topic == f"tickers.{symbol}":
                last_price, _, accepted = _update_ticker_price(
                    payload, ticker_cursor, engine, symbol, buffered_deltas.generation
                )
                if not accepted:
                    last_price = None
            elif topic == f"orderbook.full.{symbol}":
                buffer_result = buffer_orderbook_delta(
                    buffered_deltas, _receive_book_delta(payload), sync_counters
                )
                if len(buffered_deltas) > 10000:
                    raise RuntimeError("Too many buffered deltas during snapshot sync")
                if buffer_result == "reset":
                    snapshot, snapshot_last_price = await _fetch_snapshot_while_buffering(
                        websocket, symbol, trade_flow, buffered_deltas, sync_counters,
                        trade_cursor, engine, ticker_cursor, buffered_deltas.generation,
                    )
                    if snapshot_last_price is not None:
                        last_price = snapshot_last_price

        orderbook, _ = build_synchronized_orderbook(
            snapshot, buffered_deltas
        )
        latest_delta = buffered_deltas[-1] if buffered_deltas else {}
        book_received_mono = latest_delta.get("_received_monotonic", monotonic())
        book_received_at = latest_delta.get("_received_at", datetime.now(timezone.utc))
        book_message_ts = int(
            latest_delta.get("_message_ts", snapshot.get("ts") or int(time() * 1000))
        )
        book_cts = latest_delta.get("_cts", snapshot.get("cts"))
        book_delivery_lag = _delivery_lag_ms(
            engine, symbol, "orderbook", book_message_ts,
            int(book_received_at.timestamp() * 1000),
        )
        engine.record_orderbook_market_data(
            symbol,
            message_time_ms=book_message_ts,
            cts_ms=int(book_cts) if book_cts is not None else None,
            sequence=orderbook.sequence,
            update_id=orderbook.update_id,
            received_monotonic=book_received_mono,
            received_at=book_received_at,
            delivery_lag_ms=book_delivery_lag,
            synchronized=orderbook.synchronized,
            generation=buffered_deltas.generation,
        )

        logger.info(
            "%s generation=%d orderbook synchronized at %s: snapshot(seq=%s,u=%s), current(seq=%s,u=%s), "
            "buffer accepted=%d discarded=%d resets=%d, depth bids=%d asks=%d, "
            "price_event=%s price_age=%s",
            symbol,
            buffered_deltas.generation,
            datetime.now(timezone.utc).isoformat(timespec="seconds"),
            snapshot["seq"], snapshot["u"], orderbook.sequence, orderbook.update_id,
            sync_counters["accepted"], sync_counters["discarded"],
            sync_counters["resets"], len(orderbook.bids), len(orderbook.asks),
            engine.get_market_data_health(symbol)["price_trade_id"],
            engine.get_market_data_health(symbol)["price_age_seconds"],
        )
        engine.reset_strategy_state(symbol)

        flow = trade_flow.get_flow()
        engine.set_feed_status(symbol, "connected")
        if (
            last_price is not None
            and engine.get_market_data_health(symbol)["fresh"]
        ):
            pair_settings = engine.pair_settings.get(symbol, pair_settings)
            result = analyze_synced_orderbook(
                orderbook, last_price, flow, pair_settings, wall_tracker,
                connection_generation=buffered_deltas.generation,
                active_pending_wall_ids=_active_pending_wall_ids(engine, symbol),
                atr_required=engine.uses_atr_geometry(symbol),
                atr_geometry=engine.current_atr_geometry(symbol),
            )
            engine.record_wall_analysis(symbol, last_price, result)
            stable_walls = result["stable_walls"]
            last_analysis_log_at = _log_analysis_if_due(
                symbol, orderbook, last_price, result, last_analysis_log_at
            )
            await engine.process_market_update(
                symbol, last_price, stable_walls, result["wall_events"],
                result["candidates"], price_updated=True,
            )
            pending_reconciled = True
            engine.market_reconciliation_required.discard(symbol.upper())
        while (
            engine.mode not in {EngineMode.STOPPING, EngineMode.STOPPED}
            and engine.should_run_market_feed(symbol)
        ):
            payload = json.loads(await websocket.recv())
            _check_subscription(payload)
            topic = payload.get("topic")

            if topic == f"publicTrade.{symbol}":
                _update_flow(trade_flow, payload, trade_cursor, engine, symbol)
                flow = trade_flow.get_flow()
                continue

            if topic == f"tickers.{symbol}":
                last_price, price_changed, accepted = _update_ticker_price(
                    payload, ticker_cursor, engine, symbol, buffered_deltas.generation
                )
                if not accepted or last_price is None:
                    continue
                needs_reconciliation = (
                    not pending_reconciled
                    or symbol.upper() in engine.market_reconciliation_required
                )
                if not price_changed and not needs_reconciliation:
                    continue
                health = engine.get_market_data_health(symbol)
                if not health["fresh"]:
                    continue
                # Consume a fresh crossing for plans admitted by the prior
                # complete snapshot before Scanner/WallTracker can invalidate
                # their wall on this same market move.
                engine.record_ticker_entry_candidates(symbol, last_price)
                await engine.process_confirmed_entry_tick(
                    symbol, last_price, event_source="ticker"
                )
                flow = trade_flow.get_flow()
                pair_settings = engine.pair_settings.get(symbol, pair_settings)
                result = analyze_synced_orderbook(
                    orderbook, last_price, flow, pair_settings, wall_tracker,
                    connection_generation=buffered_deltas.generation,
                    active_pending_wall_ids=_active_pending_wall_ids(engine, symbol),
                    atr_required=engine.uses_atr_geometry(symbol),
                    atr_geometry=engine.current_atr_geometry(symbol),
                )
                engine.record_wall_analysis(symbol, last_price, result)
                stable_walls = result["stable_walls"]
                last_analysis_log_at = _log_analysis_if_due(
                    symbol, orderbook, last_price, result, last_analysis_log_at
                )
                await engine.process_market_update(
                    symbol, last_price, stable_walls, result["wall_events"],
                    result["candidates"], price_updated=True,
                    entry_preprocessed=True,
                    event_source="ticker",
                )
                pending_reconciled = True
                if needs_reconciliation:
                    engine.market_reconciliation_required.discard(symbol.upper())
                continue

            if topic != f"orderbook.full.{symbol}":
                continue

            pair_settings = engine.pair_settings.get(symbol, pair_settings)
            wall_tracker.min_age_seconds = max(40.0, pair_settings.min_wall_age_seconds)
            wall_tracker.consumed_ratio = pair_settings.consumed_ratio
            delta = _receive_book_delta(payload)
            try:
                apply_orderbook_delta(orderbook, delta)
            except RuntimeError as error:
                engine.mark_orderbook_unsynchronized(symbol)
                logger.warning(
                    "%s generation=%d invalidated local orderbook at seq=%s u=%s",
                    symbol, buffered_deltas.generation, delta.get("seq"), delta.get("u"),
                )
                raise RuntimeError(
                    f"Orderbook sequence issue for {symbol}; resynchronizing"
                ) from error
            book_received_at = delta["_received_at"]
            book_message_ts = delta["_message_ts"]
            book_cts = delta.get("_cts")
            engine.record_orderbook_market_data(
                symbol,
                message_time_ms=book_message_ts,
                cts_ms=int(book_cts) if book_cts is not None else None,
                sequence=orderbook.sequence,
                update_id=orderbook.update_id,
                received_monotonic=delta["_received_monotonic"],
                received_at=book_received_at,
                delivery_lag_ms=_delivery_lag_ms(
                    engine, symbol, "orderbook", book_message_ts,
                    int(book_received_at.timestamp() * 1000),
                ),
                synchronized=orderbook.synchronized,
                generation=buffered_deltas.generation,
            )
            # The REST ticker is best-effort during initial synchronization. Until
            # the trade stream provides a price, keep applying book deltas but do
            # not try to calculate price-relative wall distance with None.
            if (
                last_price is None
                or not engine.get_market_data_health(symbol)["fresh"]
            ):
                continue
            result = analyze_synced_orderbook(
                orderbook, last_price, flow, pair_settings, wall_tracker,
                connection_generation=buffered_deltas.generation,
                active_pending_wall_ids=_active_pending_wall_ids(engine, symbol),
                atr_required=engine.uses_atr_geometry(symbol),
                atr_geometry=engine.current_atr_geometry(symbol),
            )
            engine.record_wall_analysis(symbol, last_price, result)
            walls = result["candidates"]
            wall_events = result["wall_events"]
            stable_walls = result["stable_walls"]
            last_analysis_log_at = _log_analysis_if_due(
                symbol, orderbook, last_price, result, last_analysis_log_at
            )
            if last_price is not None:
                pending_reconciled = True
                events = await engine.process_market_update(
                    symbol, last_price, stable_walls, wall_events, walls,
                    price_updated=False,
                    event_source="orderbook",
                )


async def _historical_level_worker(symbol: str, engine: TradingEngine) -> None:
    while (
        engine.mode not in {EngineMode.STOPPING, EngineMode.STOPPED}
        and engine.should_run_market_feed(symbol)
    ):
        settings = engine.pair_settings.get(symbol.upper())
        if settings is None:
            return
        try:
            snapshot = await fetch_historical_level_snapshot(
                symbol, settings, atr_enabled=engine.uses_atr_geometry(symbol))
        except asyncio.CancelledError:
            raise
        except Exception as error:
            engine.set_historical_levels(symbol, (), f"{type(error).__name__}: {error}")
            logger.warning(
                "%s historical level refresh failed (%s)", symbol, type(error).__name__
            )
        else:
            engine.set_historical_levels(
                symbol,
                snapshot["strategy_levels"],
                candles_analyzed=snapshot["candles_analyzed"],
                applied_settings=snapshot["settings"],
                diagnostic_levels=snapshot["levels"],
                closed_candles=tuple(snapshot["candles"]),
            )
            logger.info(
                "%s historical levels refreshed timeframe=%s candles=%d levels=%d",
                symbol, snapshot["settings"]["historical_level_timeframe"],
                snapshot["candles_analyzed"], len(snapshot["levels"]),
            )
        delay = float(settings.historical_level_refresh_seconds)
        if engine.uses_atr_geometry(symbol):
            # Refresh once at each new closed 5m bar, not 300s after the end
            # of the preceding HTTP/CPU calculation (which would drift).
            remaining = (BAR_MS - int(time()*1000) % BAR_MS)/1000 + 1.0
            delay = min(delay, remaining)
            if engine.current_atr_geometry(symbol) is None:
                delay = min(delay, 5.0)  # Bounded recovery; new admissions remain closed.
        await asyncio.sleep(max(1.0, delay))


async def market_data_worker(
    symbol: str,
    engine: TradingEngine,
    pair_settings: PairSettings,
) -> None:
    delay = 1.0
    last_log_at = 0.0
    levels_task = asyncio.create_task(
        _historical_level_worker(symbol, engine),
        name=f"historical-levels-{symbol.lower()}",
    )
    try:
        while (
            engine.mode not in {EngineMode.STOPPING, EngineMode.STOPPED}
            and engine.should_run_market_feed(symbol)
        ):
            engine.set_feed_status(symbol, "connecting")
            try:
                await _run_connection(
                    symbol, engine, engine.pair_settings.get(symbol.upper(), pair_settings)
                )
                delay = 1.0
                if engine.mode in {EngineMode.STOPPING, EngineMode.STOPPED}:
                    engine.set_feed_status(symbol, "stopped")
                elif not engine.pair_settings.get(symbol, pair_settings).enabled:
                    engine.set_feed_status(symbol, "stopped")
            except asyncio.CancelledError:
                engine.set_feed_status(symbol, "stopped")
                raise
            except Exception as error:
                if engine.feed_status.get(symbol) == "connected":
                    _log_reconnect_stable_resets(
                        symbol, engine, engine.pair_settings.get(symbol, pair_settings)
                    )
                engine.set_feed_status(symbol, "reconnecting", error)
                now = monotonic()
                if now - last_log_at >= 30:
                    logger.warning(
                        "Market feed %s disconnected; reconnecting in %.1fs",
                        symbol, delay,
                        exc_info=(type(error), error, error.__traceback__),
                    )
                    last_log_at = now
                if engine.mode in {EngineMode.STOPPING, EngineMode.STOPPED}:
                    break
                await asyncio.sleep(delay)
                delay = min(delay * 2, 30.0)
    finally:
        levels_task.cancel()
        await asyncio.gather(levels_task, return_exceptions=True)
        engine.set_feed_status(symbol, "stopped")


async def main() -> None:
    """Standalone market-data entry point retained for local exploration."""
    from .engine import TradingEngine
    from .settings import TradingSettings

    settings = PairSettings(symbol=DEFAULT_SYMBOL)
    engine = TradingEngine(
        {DEFAULT_SYMBOL: settings},
        TradingSettings(),
    )
    engine.start()
    await market_data_worker(DEFAULT_SYMBOL, engine, settings)


if __name__ == "__main__":
    asyncio.run(main())

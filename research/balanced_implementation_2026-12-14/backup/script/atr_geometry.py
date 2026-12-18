"""One ATR14/RMA price-geometry policy for False Breakout (model B).

No database/startup imports. Reference values are versioned, shipped with code,
and independent of mutable live pair settings. Distances are never clipped.
"""
from dataclasses import dataclass, replace
from datetime import datetime, timezone
from hashlib import sha256
import json
from math import isclose, isfinite
from pathlib import Path
from types import MappingProxyType
from functools import cached_property, lru_cache
from .atr_exits import scenario_policy, policy_bps

BAR_MS = 300_000
MIN_HISTORY = 250  # RMA seed error decays for >230 updates before use.
REFERENCE = json.loads(Path(__file__).with_name('false_breakout_atr_reference.json').read_text(encoding='utf-8'))
CONFIG_HASH = sha256(json.dumps(REFERENCE, sort_keys=True, separators=(',', ':')).encode()).hexdigest()
PARAMETERS = tuple(next(iter(REFERENCE['pairs'].values()))['original'])
REFERENCE_PAIRS = MappingProxyType(REFERENCE['pairs'])


class ATRGeometryError(ValueError):
    pass


def _saved_exit_policy(metadata, geometry):
    try:
        return scenario_policy(metadata.get('scenario') or {}, geometry)
    except (KeyError, TypeError, ValueError, ArithmeticError) as error:
        raise ATRGeometryError(str(error)) from error


def _time(value):
    if isinstance(value, str):
        value = datetime.fromisoformat(value.replace('Z', '+00:00'))
    if not isinstance(value, datetime) or value.tzinfo is None:
        raise ATRGeometryError('ATR timestamps must be timezone aware')
    return value.astimezone(timezone.utc)


def _positive(value):
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not isfinite(value) or value <= 0:
        raise ATRGeometryError('ATR/geometry values must be finite and positive')
    return float(value)


@dataclass(frozen=True)
class ATRGeometry:
    symbol: str
    atr_price: float
    atr_bps: float
    last_close: float
    candle_end: str
    calculated_at: str
    reference_atr_bps: float
    scale: float
    configuration_version: str
    configuration_sha256: str
    original_parameters: tuple
    applied_parameters: tuple

    def as_metadata(self):
        data = {k: getattr(self, k) for k in (
            'symbol', 'atr_price', 'atr_bps', 'last_close', 'candle_end', 'calculated_at',
            'reference_atr_bps', 'scale', 'configuration_version', 'configuration_sha256')}
        data.update(model='B', schema_version=1, timeframe='5m', period=14, smoothing='RMA',
                    reference_period='2026-11-30 Europe/Moscow',
                    original_parameters=dict(self.original_parameters),
                    applied_parameters=dict(self.applied_parameters))
        data['snapshot_id'] = sha256(json.dumps(data, sort_keys=True, separators=(',', ':'), allow_nan=False).encode()).hexdigest()
        return data

    @classmethod
    def from_metadata(cls, data):
        """Validate the frozen payload, not a recalculation from current ATR."""
        try:
            if (data['model'] != 'B' or data['schema_version'] != 1 or data['period'] != 14
                    or data['timeframe'] != '5m' or data['smoothing'] != 'RMA'):
                raise ATRGeometryError('Unknown ATR geometry format')
            original = data['original_parameters']; applied = data['applied_parameters']
            if set(original) != set(PARAMETERS) or set(applied) != set(PARAMETERS):
                raise ATRGeometryError('Incomplete frozen geometry')
            numeric = {k: _positive(data[k]) for k in ('atr_price', 'atr_bps', 'last_close', 'reference_atr_bps', 'scale')}
            if not isclose(numeric['atr_bps'], numeric['atr_price']/numeric['last_close']*10000, rel_tol=1e-12):
                raise ATRGeometryError('ATR units disagree')
            if not isclose(numeric['scale'], numeric['atr_bps']/numeric['reference_atr_bps'], rel_tol=1e-12):
                raise ATRGeometryError('ATR scale disagrees')
            for name in PARAMETERS:
                a = _positive(applied[name]); b = _positive(original[name])
                maximum = 1 if name == 'historical_level_pctbound' else 10000
                if a >= maximum or not isclose(a, b*numeric['scale'], rel_tol=1e-12):
                    raise ATRGeometryError('Invalid/unscaled price parameter: '+name)
            if _time(data['candle_end']) > _time(data['calculated_at']):
                raise ATRGeometryError('Future ATR candle')
            result = cls(symbol=str(data['symbol']).upper(), **numeric,
                         candle_end=data['candle_end'], calculated_at=data['calculated_at'],
                         configuration_version=str(data['configuration_version']),
                         configuration_sha256=str(data['configuration_sha256']),
                         original_parameters=tuple(sorted(original.items())),
                         applied_parameters=tuple(sorted(applied.items())))
            if result.as_metadata()['snapshot_id'] != data['snapshot_id']:
                raise ATRGeometryError('Frozen ATR snapshot checksum mismatch')
            return result
        except (KeyError, TypeError, ValueError, OverflowError) as error:
            raise ATRGeometryError(str(error)) from error

    @cached_property
    def snapshot_id(self):
        return self.as_metadata()['snapshot_id']

    @lru_cache(maxsize=256)
    def settings(self, base):
        if base.symbol.upper() != self.symbol:
            raise ATRGeometryError('ATR symbol mismatch')
        return replace(base, **dict(self.applied_parameters))

    def require_current(self, now, event_at=None):
        now = _time(now)
        event = min(now, _time(event_at)) if event_at is not None else now
        end_ms = int(_time(self.candle_end).timestamp()*1000)
        if (end_ms != int(event.timestamp()*1000)//BAR_MS*BAR_MS
                or _time(self.calculated_at) > now
                or _time(self.candle_end) < _time(REFERENCE['reference_end_utc'])):
            raise ATRGeometryError('ATR is stale/future or reference was not yet known')
        return self


def geometry_from_candles(symbol, candles, *, now=None):
    """Continuous validated closed 5m OHLC only; Wilder seed then RMA14."""
    now = _time(now or datetime.now(timezone.utc)); now_ms = int(now.timestamp()*1000)
    symbol = symbol.upper()
    if symbol not in REFERENCE_PAIRS:
        raise ATRGeometryError('No approved ATR reference for '+symbol)
    tr_values = []; previous = None; previous_start = None; last_close = None
    for candle in candles:
        start = int(_time(candle['start_time']).timestamp()*1000)
        if start+BAR_MS > now_ms:
            continue  # Unclosed OHLC never contributes, even to the RMA seed.
        if start % BAR_MS or (previous_start is not None and start-previous_start != BAR_MS):
            raise ATRGeometryError('ATR candles duplicated, unordered or discontinuous')
        o, high, low, close = (_positive(candle[k]) for k in ('open', 'high', 'low', 'close'))
        if high < max(o, low, close) or low > min(o, high, close):
            raise ATRGeometryError('Corrupt ATR OHLC')
        tr_values.append(max(high-low, abs(high-previous), abs(low-previous)) if previous is not None else high-low)
        previous = last_close = close; previous_start = start
    if len(tr_values) < MIN_HISTORY:
        raise ATRGeometryError('Insufficient ATR warmup history')
    atr = sum(tr_values[:14])/14
    for tr in tr_values[14:]:
        atr += (tr-atr)/14
    atr = _positive(atr); atr_bps = atr/last_close*10000
    reference = REFERENCE_PAIRS[symbol]; scale = atr_bps/reference['reference_atr_bps']
    original = reference['original']; applied = {k: v*scale for k, v in original.items()}
    geometry = ATRGeometry(symbol, atr, atr_bps, last_close,
        datetime.fromtimestamp((previous_start+BAR_MS)/1000, timezone.utc).isoformat(),
        now.isoformat(), reference['reference_atr_bps'], scale, REFERENCE['version'], CONFIG_HASH,
        tuple(sorted(original.items())), tuple(sorted(applied.items())))
    # Apply the same domain/checksum validation used on restored scenarios.
    return ATRGeometry.from_metadata(geometry.as_metadata()).require_current(now)


def validate_frozen_trade(trade):
    """Protect restored ATR plans from live settings or partial metadata edits."""
    if trade.get('atr_geometry_restore_error'):
        raise ATRGeometryError(trade['atr_geometry_restore_error'])
    metadata = trade.get('strategy_metadata') or {}
    scenario = metadata.get('scenario') or {}
    frozen = scenario.get('atr_geometry')
    top = metadata.get('atr_geometry')
    if scenario.get('exit_policy') is not None:
        if frozen is None:
            raise ATRGeometryError('Trade lost its frozen ATR provenance')
    if frozen is None and top is None:
        return  # Pre-ATR records remain pre-ATR; never invent their snapshot.
    if frozen is None or top != frozen:
        raise ATRGeometryError('Inconsistent saved ATR provenance')
    geometry = ATRGeometry.from_metadata(frozen)
    if geometry.symbol != str(trade['symbol']).upper():
        raise ATRGeometryError('Frozen trade symbol mismatch')
    applied = dict(geometry.applied_parameters)
    policy = _saved_exit_policy(metadata, geometry)
    anchor = trade.get('entry_fill_price') if trade.get('status') in {'open', 'closed'} else None
    expected = (policy_bps(policy, anchor or trade['entry_price']) if policy is not None else
                {key: applied['false_breakout_'+key] for key in ('take_profit_bps', 'stop_loss_bps')})
    for field in ('take_profit_bps', 'stop_loss_bps'):
        if not isclose(_positive(trade[field]), expected[field], rel_tol=1e-12):
            raise ATRGeometryError('Trade levels disagree with frozen ATR')


def restore_frozen_pending_bps(trade):
    """NUMERIC(18,8) is a display/storage projection; JSON is the exact snapshot.

    Restore only precision lost by SQL, never re-fit or backfill legacy plans.
    No prices, metadata, CLOSED rows or OPEN exits are changed here.
    """
    if trade.get('status') != 'pending':
        return
    metadata = trade.get('strategy_metadata') or {}
    frozen = (metadata.get('scenario') or {}).get('atr_geometry')
    if frozen is None:
        return
    if metadata.get('atr_geometry') != frozen:
        raise ATRGeometryError('Inconsistent saved ATR provenance')
    geometry = ATRGeometry.from_metadata(frozen)
    if geometry.symbol != str(trade['symbol']).upper():
        raise ATRGeometryError('Frozen pending symbol mismatch')
    applied = dict(geometry.applied_parameters)
    policy = _saved_exit_policy(metadata, geometry)
    expected = (policy_bps(policy, trade['entry_price']) if policy is not None else
                {key: applied['false_breakout_'+key] for key in ('take_profit_bps', 'stop_loss_bps')})
    restored = {}
    for field in ('take_profit_bps', 'stop_loss_bps'):
        exact = expected[field]
        if not isclose(_positive(trade[field]), exact, rel_tol=1e-14, abs_tol=5.01e-9):
            raise ATRGeometryError('Saved bps differ by more than SQL rounding')
        restored[field] = exact
    trade.update(restored)

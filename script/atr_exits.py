"""Individual, scenario-frozen absolute ATR exits. No account/fee changes."""
from decimal import Decimal, ROUND_CEILING, ROUND_FLOOR
from hashlib import sha256
import json
from pathlib import Path

from .trade_levels import calculate_levels_from_distances, estimate_trade_outcomes

CONFIG = json.loads(Path(__file__).with_name('false_breakout_atr_exits.json').read_text(encoding='utf-8'))
BALANCED = 'balanced_atr_150'
LEGACY = 'legacy_time30'


class BalancedExitError(ValueError):
    """Stable rejection code for a plan that must never reach virtual Entry."""


def entry_rejection(symbol):
    mode = CONFIG.get('mode', LEGACY)
    if mode == LEGACY:
        return None
    if mode != BALANCED:
        return 'UNKNOWN_EXIT_POLICY_MODE'
    if symbol in CONFIG.get('disabled_pairs', ()):
        return 'BALANCED_PAIR_DISABLED'
    if symbol not in CONFIG['pairs']:
        return 'BALANCED_UNKNOWN_PAIR'
    return None


def admission_rejection(symbol, geometry):
    reason = entry_rejection(symbol)
    if reason:
        return reason
    if CONFIG.get('mode', LEGACY) == BALANCED and geometry is None:
        return 'BALANCED_ATR_REQUIRED'
    return None


def is_balanced(policy):
    return bool(policy and policy.get('strategy_revision') == BALANCED)


def _digest(value):
    return sha256(json.dumps(value, sort_keys=True, separators=(',', ':')).encode()).hexdigest()


def freeze_exit_policy(geometry):
    # Legacy non-ATR callers/restored plans keep their original exits.
    if geometry is None:
        return None
    reason = admission_rejection(geometry.symbol, geometry)
    if reason:
        raise BalancedExitError(reason)
    mode = CONFIG.get('mode', LEGACY)
    config = CONFIG.get(LEGACY, CONFIG) if mode == LEGACY else CONFIG
    tp, sl = config['pairs'][geometry.symbol]
    value = dict(schema_version=2 if mode == BALANCED else 1, symbol=geometry.symbol,
                 k_tp=tp, k_sl=sl, atr_price=str(geometry.atr_price),
                 max_holding_seconds=None if mode == BALANCED else config.get('max_holding_seconds'),
                 strategy_revision=mode,
                 geometry_id=geometry.snapshot_id, config_sha256=_digest(config))
    if mode == BALANCED:
        value.update(tp_cap_bps=config['tp_cap_bps'],
                     max_planned_sl_loss_usdt=config['max_planned_sl_loss_usdt'],
                     roundtrip_fee_bps=config['fit_fee_bps'])
    return {**value, 'snapshot_sha256': _digest(value)}


def scenario_policy(scenario, geometry):
    policy = scenario.get('exit_policy')
    if policy is None:
        return None
    body = {k: v for k, v in policy.items() if k != 'snapshot_sha256'}
    if (policy.get('snapshot_sha256') != _digest(body) or policy.get('schema_version') not in (1, 2)
            or geometry is None or policy.get('symbol') != geometry.symbol
            or policy.get('geometry_id') != geometry.snapshot_id
            or Decimal(policy['atr_price']) != Decimal(str(geometry.atr_price))):
        raise ValueError('Inconsistent frozen ATR exits')
    for key in ('k_tp', 'k_sl', 'atr_price'):
        value = Decimal(policy[key])
        if not value.is_finite() or value <= 0:
            raise ValueError('Invalid frozen ATR exit distance')
    holding = policy.get('max_holding_seconds')
    if holding is not None and (type(holding) is not int or holding <= 0):
        raise ValueError('Invalid frozen maximum holding time')
    if policy.get('schema_version') == 2:
        if (not is_balanced(policy) or holding is not None
                or Decimal(policy['tp_cap_bps']) != Decimal('150')
                or Decimal(policy['max_planned_sl_loss_usdt']) != Decimal('30')
                or Decimal(policy['roundtrip_fee_bps']) != Decimal('7.2')):
            raise ValueError('Invalid Balanced exit snapshot')
    elif is_balanced(policy):
        raise ValueError('Balanced exits require schema version 2')
    # Restoration uses the saved snapshot, never the currently selected policy.
    return policy


def policy_bps(policy, entry):
    atr = Decimal(policy['atr_price'])
    entry = Decimal(str(entry))
    tp = Decimal(policy['k_tp']) * atr / entry * 10000
    if is_balanced(policy):
        tp = min(tp, Decimal(policy['tp_cap_bps']))
    return {'take_profit_bps': float(tp),
            'stop_loss_bps': float(Decimal(policy['k_sl']) * atr / entry * 10000)}


def policy_levels(policy, *, side, entry_price, tick_size):
    atr = Decimal(policy['atr_price'])
    entry, tick = Decimal(str(entry_price)), Decimal(str(tick_size))
    distance = Decimal(policy['k_tp']) * atr
    if is_balanced(policy):
        distance = min(distance, entry * Decimal(policy['tp_cap_bps']) / 10000)
    try:
        levels = calculate_levels_from_distances(side=side, entry_price=entry, tick_size=tick,
            take_profit_distance=distance,
            stop_loss_distance=Decimal(policy['k_sl']) * atr)
    except ValueError as error:
        if is_balanced(policy):
            raise BalancedExitError('BALANCED_INVALID_ROUNDED_LEVELS') from error
        raise
    if is_balanced(policy):
        # Preserve outward ATR rounding; clamp only the TP to the inner cap tick.
        cap = entry * Decimal(policy['tp_cap_bps']) / 10000
        limit = ((entry + cap if side == 'long' else entry - cap) / tick).to_integral_value(
            rounding=ROUND_FLOOR if side == 'long' else ROUND_CEILING) * tick
        levels['take_profit'] = (min if side == 'long' else max)(levels['take_profit'], limit)
        tp, sl = levels['take_profit'], levels['stop_loss']
        if not (0 < sl < entry < tp if side == 'long' else 0 < tp < entry < sl):
            raise BalancedExitError('BALANCED_INVALID_ROUNDED_LEVELS')
        if abs(tp - entry) / entry * 10000 > Decimal(policy['tp_cap_bps']):
            raise BalancedExitError('BALANCED_TP_CAP_EXCEEDED')
    return levels


def validate_policy_risk(policy, levels, *, side, notional, fee_rate):
    if not is_balanced(policy):
        return
    # Preserve the execution fee snapshot. Admission must cover at least the
    # research's full round trip, and also the actual saved rate if higher.
    rate = max(Decimal(str(fee_rate)), Decimal(policy['roundtrip_fee_bps']) / 20000)
    outcomes = estimate_trade_outcomes(side=side, entry_price=levels['entry_price'],
        take_profit_price=levels['take_profit'], stop_loss_price=levels['stop_loss'],
        position_notional_usdt=notional, taker_fee_rate=rate)
    if outcomes['tp_net_pnl_usdt'] <= 0:
        raise BalancedExitError('BALANCED_TP_DOES_NOT_COVER_FEES')
    if -outcomes['sl_net_pnl_usdt'] > Decimal(policy['max_planned_sl_loss_usdt']):
        raise BalancedExitError('BALANCED_SL_RISK_GT30')



"""Individual, scenario-frozen absolute ATR exits. No account/fee changes."""
from decimal import Decimal
from hashlib import sha256
import json
from pathlib import Path

from .trade_levels import calculate_levels_from_distances

CONFIG = json.loads(Path(__file__).with_name('false_breakout_atr_exits.json').read_text(encoding='utf-8'))


def _digest(value):
    return sha256(json.dumps(value, sort_keys=True, separators=(',', ':')).encode()).hexdigest()


def freeze_exit_policy(geometry):
    # Legacy non-ATR callers/restored plans keep their original exits.
    if geometry is None:
        return None
    tp, sl = CONFIG['pairs'][geometry.symbol]
    value = dict(schema_version=1, symbol=geometry.symbol,
                 k_tp=tp, k_sl=sl, atr_price=str(geometry.atr_price),
                 max_holding_seconds=CONFIG['max_holding_seconds'],
                 geometry_id=geometry.snapshot_id, config_sha256=_digest(CONFIG))
    return {**value, 'snapshot_sha256': _digest(value)}


def scenario_policy(scenario, geometry):
    policy = scenario.get('exit_policy')
    if policy is None:
        return None
    body = {k: v for k, v in policy.items() if k != 'snapshot_sha256'}
    if (policy.get('snapshot_sha256') != _digest(body) or policy.get('schema_version') != 1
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
    # Restoration uses the saved snapshot, never the currently selected policy.
    return policy


def policy_bps(policy, entry):
    atr = Decimal(policy['atr_price'])
    entry = Decimal(str(entry))
    return {name: float(Decimal(policy[key]) * atr / entry * 10000)
            for name, key in (('take_profit_bps', 'k_tp'), ('stop_loss_bps', 'k_sl'))}


def policy_levels(policy, *, side, entry_price, tick_size):
    atr = Decimal(policy['atr_price'])
    return calculate_levels_from_distances(side=side, entry_price=entry_price, tick_size=tick_size,
        take_profit_distance=Decimal(policy['k_tp']) * atr,
        stop_loss_distance=Decimal(policy['k_sl']) * atr)



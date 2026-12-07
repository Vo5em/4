"""Pure research specification. Never imported by the production application."""
from dataclasses import dataclass,asdict
import math
GEOMETRY={
 'max_wall_distance_bps':('Scanner radius','market LastPrice',1.),
 'false_breakout_point_1_offset_bps':('Point 1','wall price',1.),
 'false_breakout_point_2_distance_bps':('Point 2','rounded Point 1',1.),
 'max_wall_level_distance_bps':('Wall-level tolerance','historical level price',1.),
 'historical_level_touch_zone_bps':('Touch zone','historical level price',1.),
 'historical_level_touch_reset_bps':('Touch reset','historical level price',1.),
 'historical_level_break_confirm_bps':('Phase confirmation offset','historical level price',1.),
 'historical_level_pctbound':('Trendln cluster width','running cluster mean',10000.),
 'false_breakout_take_profit_bps':('Take Profit','actual Entry fill',1.),
 'false_breakout_stop_loss_bps':('Stop Loss','actual Entry fill',1.),
 'false_breakout_adaptive_offset_bps':('V3 target offset, inactive','target reference',1.),
 'false_breakout_adaptive_min_take_profit_bps':('V3 TP floor, inactive','Entry',1.)}
ACTIVE=[k for k in GEOMETRY if not k.startswith('false_breakout_adaptive_')]
def values(pair):return {k:float(pair[k])*spec[2] for k,spec in GEOMETRY.items() if pair.get(k) is not None}
def factor(atr,reference,model='B',bounds=(.5,2.)):
    if not all(math.isfinite(x) and x>0 for x in [atr,reference]):raise ValueError('ATR and reference must be finite and positive')
    s=atr/reference
    if model=='A':return 1.
    if model=='B':return s
    if model=='C':
        lo,hi=bounds
        if not (math.isfinite(lo) and math.isfinite(hi) and 0<lo<=hi):raise ValueError('Invalid common factor bounds')
        return min(hi,max(lo,s))
    raise ValueError('Unknown model')
@dataclass(frozen=True)
class FrozenGeometry:
    model:str
    scenario_ms:int
    atr_bar_end_ms:int
    atr_bps:float
    reference_bps:float
    scale:float
    geometry_bps:tuple
    def to_json_value(self):return asdict(self)
    @classmethod
    def from_json_value(cls,value):
        value=dict(value);value['geometry_bps']=tuple(tuple(x) for x in value['geometry_bps'])
        return cls(**value)
def freeze(pair,atr,reference,scenario_ms,bar_end_ms,model='B',bounds=(.5,2.)):
    if bar_end_ms>scenario_ms or scenario_ms-bar_end_ms>=600000:raise ValueError('ATR candle is future or stale')
    s=factor(atr,reference,model,bounds)
    out={k:v*s for k,v in values(pair).items()}
    if any(not 0<x<10000 for x in out.values()):raise ValueError('Geometry out of price-domain bounds')
    return FrozenGeometry(model,int(scenario_ms),int(bar_end_ms),float(atr),float(reference),s,tuple(sorted(out.items())))

"""Pure tick-grid diagnostics on a hypothetical wall at the latest closed price."""
import sys,importlib.util
from analyze import *
source=OUT/'inputs/trade_levels.py'
if not source.exists():source=ROOT/'script/trade_levels.py'
spec=importlib.util.spec_from_file_location('pure_trade_levels',source);tl=importlib.util.module_from_spec(spec);spec.loader.exec_module(tl)
def case(wall,tick,pair,scale,wall_side):
    b=values(pair);p1,p2=tl.calculate_false_breakout_points(wall_side=wall_side,wall_price=wall,tick_size=tick,point_1_offset_bps=b['false_breakout_point_1_offset_bps']*scale,point_2_distance_bps=b['false_breakout_point_2_distance_bps']*scale)
    side='long' if wall_side=='buy' else 'short';levels=tl.calculate_levels_from_entry(side=side,entry_price=wall,tick_size=tick,take_profit_bps=b['false_breakout_take_profit_bps']*scale,stop_loss_bps=b['false_breakout_stop_loss_bps']*scale)
    fields=[('P1',wall,float(p1),b['false_breakout_point_1_offset_bps']),('P2',float(p1),float(p2),b['false_breakout_point_2_distance_bps']),('TP',wall,float(levels['take_profit']),b['false_breakout_take_profit_bps']),('SL',wall,float(levels['stop_loss']),b['false_breakout_stop_loss_bps'])]
    return [{'component':name,'actual_bps':abs(end-start)/start*10000,'ideal_bps':v*scale,'ticks':abs(end-start)/tick,'rounding_error_bps':abs(end-start)/start*10000-v*scale,'rounding_relative_error':(abs(end-start)/start*10000)/(v*scale)-1} for name,start,end,v in fields]
def main():
    refs=read('references.json');config=read('configuration_evidence.json');rows=[]
    for r in refs:
        pair=config['pairs'][r['symbol']]
        for model in ['A','B','C']:
            s=factor(r['current_atr'],r['reference'],model)
            for side in ['buy','sell']:
                for x in case(r['current_price'],r['tick'],pair,s,side):rows.append({'symbol':r['symbol'],'model':model,'wall_side':side,'scale':s,**x})
    save('quantization.json',rows);export('quantization.csv',rows)
    print('max rounding relative',max(rows,key=lambda x:x['rounding_relative_error']))
    print('ADA',[(r['model'],r['wall_side'],r['component'],round(r['ideal_bps'],2),round(r['actual_bps'],2),round(r['ticks'],3)) for r in rows if r['symbol']=='ADAUSDT' and r['component']=='P1'])
if __name__=='__main__':main()

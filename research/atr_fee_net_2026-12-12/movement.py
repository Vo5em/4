"""Declared-window movements and local prominence extrema, not entry rules."""
from collections import defaultdict
import json,gzip,csv,math
import numpy as np
from scipy.signal import find_peaks
from scipy.stats import spearmanr
from passage import Tape,OUT,ms,iso_us,prices
def load(n):return json.loads((OUT/n).read_text(encoding='utf-8'))
def q(a,p=.5):return float(np.quantile(a,p)) if len(a) else None
def main():
    rows=load('inputs/trades65.json');tape=Tape();features=[];turns=[];firsts=[]
    for r in rows:
        end=min(r['open_ms']+6*3600000,tape.cut);p=tape.path(r,end_ms=end);original=p.extrema(r['open_ms'],r['close_ms']);long=p.extrema(r['open_ms'],end);initial=p.extrema(r['open_ms'],min(r['open_ms']+300000,end));later=p.extrema(min(r['open_ms']+300000,end),end)
        d=1 if r['side']=='long' else -1;A=r['atr_price'];e=r['fill'];individual=[]
        for seg in p.segments:
            if seg['kind']=='tick':t=seg['t'];price=seg['p'];source='public_print'
            else:t=(seg['bars'][:,0]+60000)*1000;price=seg['bars'][:,4];source='minute_close_only'
            if len(t)<3:continue
            u=(price-e)*d/A
            for side,data in [('peak',u),('trough',-u)]:
                idx,props=find_peaks(data,prominence=.25)
                for i,prom in zip(idx,props['prominences']):
                    v={'id':r['id'],'symbol':r['symbol'],'kind':side,'time_us':int(t[i]),'time_utc':iso_us(int(t[i])) if source=='public_print' else iso_us(int(t[i])-60000000)+' .. '+iso_us(int(t[i])),'time_earliest_us':int(t[i]) if source=='public_print' else int(t[i])-60000000,'time_latest_us':int(t[i]),'time_is_boundary_proxy':source!='public_print','price':float(price[i]),'signed_ATR':float(u[i]),'signed_bps':float(u[i]*A/e*10000),'prominence_ATR':float(prom),'source':source};individual.append(v);turns.append(v)
        original_bps={k.replace('_ATR_','_bps_'):v*A/e*10000 for k,v in original.items() if '_ATR_' in k}
        small=p.outcome(.25,1);opposite=p.outcome(1,.25);sym=p.outcome(.25,.25)
        def rec(outcome,first_reason,second):
            second_hit=outcome['first_'+second];reasons={v['reason'] for v in outcome['outcomes']}
            return {'definite':not outcome['unknown'] and reasons=={first_reason} and second_hit['definite'] is not None,'possible':first_reason in reasons and second_hit['possible'] is not None}
        rsmall=rec(small,'TP','SL');rreverse=rec(opposite,'SL','TP')
        ft={v['reason'] for v in sym['outcomes']}
        f={'id':r['id'],'symbol':r['symbol'],'side':r['side'],'opened_at':r['opened_at'],'closed_at':r['closed_at'],'actual_net':r['profit_usdt'],'ATR_price':A,'scale':r['scale'],'observation_end_utc':iso_us(end*1000),'observation_complete_6h':end==r['open_ms']+6*3600000,'original':original,'original_bps':original_bps,'observation_6h':long,'initial5min_MAE_ATR_lower':initial['MAE_ATR_lower'],'initial5min_MAE_ATR_upper':initial['MAE_ATR_upper'],'subsequent5min_to6h_MFE_ATR_lower':later['MFE_ATR_lower'],'subsequent5min_to6h_MFE_ATR_upper':later['MFE_ATR_upper'],'first_025':{'reasons':sorted(ft),'unknown':sym['unknown'],'ambiguous':sym['ambiguous']},'small_TP_then_large_SL':rsmall,'small_SL_then_large_TP':rreverse,'local_extrema_count':len(individual),'largest_confirmed_local_favourable_ATR':max([v['signed_ATR'] for v in individual if v['kind']=='peak']+[0]),'largest_confirmed_local_adverse_ATR':max([-v['signed_ATR'] for v in individual if v['kind']=='trough']+[0])}
        features.append(f)
        for name,value in [('symmetric025',sym),('TP025_SL1',small),('TP1_SL025',opposite)]:firsts.append({'id':r['id'],'test':name,**value})
        print(r['id'],original['retained_prints'],original['minute_bars'],flush=True)
    pair_rows=[]
    for s in sorted(load('inputs/reference.json')['pairs']):
        rr=[r for r in features if r['symbol']==s]
        dist={key:{'n':len(rr),'q25':q([r['original'][key] for r in rr],.25),'median':q([r['original'][key] for r in rr]),'q75':q([r['original'][key] for r in rr],.75)} for key in ['MFE_ATR_lower','MFE_ATR_upper','MAE_ATR_lower','MAE_ATR_upper']}
        pair_rows.append({'symbol':s,'n':len(rr),'distributions_original':dist,'complete_6h_n':sum(r['observation_complete_6h'] for r in rr),'median_MFE_6h_lower':q([r['observation_6h']['MFE_ATR_lower'] for r in rr]),'median_MAE_6h_lower':q([r['observation_6h']['MAE_ATR_lower'] for r in rr]),'first_025_favourable_definite':sum(not r['first_025']['unknown'] and r['first_025']['reasons']==['TP'] for r in rr),'first_025_adverse_definite':sum(not r['first_025']['unknown'] and r['first_025']['reasons']==['SL'] for r in rr),'first_025_ambiguous_or_unknown':sum(r['first_025']['unknown'] or len(r['first_025']['reasons'])!=1 for r in rr),'small_TP_then_large_SL_definite':sum(r['small_TP_then_large_SL']['definite'] for r in rr),'small_TP_then_large_SL_possible':sum(r['small_TP_then_large_SL']['possible'] for r in rr),'small_SL_then_large_TP_definite':sum(r['small_SL_then_large_TP']['definite'] for r in rr),'small_SL_then_large_TP_possible':sum(r['small_SL_then_large_TP']['possible'] for r in rr)})
    stats={}
    for s in ['ALL']+[r['symbol'] for r in pair_rows]:
        rr=[r for r in features if s=='ALL' or r['symbol']==s];a=[r['initial5min_MAE_ATR_lower'] for r in rr];b=[r['subsequent5min_to6h_MFE_ATR_lower'] for r in rr]
        v=spearmanr(a,b) if len(rr)>=3 and np.std(a)>0 and np.std(b)>0 else None
        stats[s]={'n':len(rr),'rho':float(v.statistic) if v and math.isfinite(v.statistic) else None,'exploratory_unadjusted_p':float(v.pvalue) if v and math.isfinite(v.pvalue) else None}
    data={'features':features,'pairs':pair_rows,'initial_MAE_vs_subsequent_MFE':stats,'tick_only_original_window_n':sum(r['original']['minute_bars']==0 and r['original']['retained_prints']>0 for r in features),'partial_6h_n':sum(not r['observation_complete_6h'] for r in features),'local_extrema_definition':'Per continuous source segment scipy prominence >=0.25 frozen ATR, retrospective descriptive pivots. Missing daily archives use minute close pivots only; no invented intraminute local-extremum order.'}
    (OUT/'movements.json').write_text(json.dumps(data,ensure_ascii=False,indent=2,allow_nan=False),encoding='utf-8');(OUT/'local_extrema.json.gz').write_bytes(gzip.compress(json.dumps(turns,separators=(',',':')).encode()));(OUT/'sequence_tests.json.gz').write_bytes(gzip.compress(json.dumps(firsts,separators=(',',':')).encode()))
    with (OUT/'local_extrema.csv').open('w',encoding='utf-8-sig',newline='') as f:w=csv.DictWriter(f,fieldnames=turns[0]);w.writeheader();w.writerows(turns)
if __name__=='__main__':main()

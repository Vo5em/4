"""Finite joint ATR grid, purged chronology, engineering hypotheses. Local only."""
from pathlib import Path
from datetime import datetime,timezone
from collections import defaultdict,Counter
from bisect import bisect_right
import json,gzip,math,csv,hashlib
import numpy as np
from scipy.stats import spearmanr
from replay import replay
OUT=Path(__file__).resolve().parent;ROOT=OUT.parents[1]
def load(name):return json.loads((OUT/name).read_text(encoding='utf-8'))
def save(name,d):
    text=json.dumps(d,ensure_ascii=False,allow_nan=False,indent=2)
    if str(name).endswith('.gz'):(OUT/name).write_bytes(gzip.compress(text.encode()))
    else:(OUT/name).write_text(text,encoding='utf-8')
def q(values,p=.5):return float(np.quantile(values,p)) if len(values) else None
def ms(s):return int(datetime.fromisoformat(s.replace('Z','+00:00')).timestamp()*1000)
def iso(t):return datetime.fromtimestamp(t/1000,timezone.utc).isoformat()
def aggregate(rows,results,field='net'):
    ids={r['id'] for r in rows};rr=[v for k,v in results.items() if k in ids];known=[x for x in rr if not x['unknown'] and x['known_outcomes']]
    result={'n':len(rr),'known':len(known),'unknown':len(rr)-len(known),'ambiguous':sum(x['ambiguous'] for x in known),'ambiguity_fraction':sum(x['ambiguous'] for x in known)/len(known) if known else None}
    for mode,key in [('lower','worst'),('upper','best')]:
        nn=[x[field+'_'+mode] for x in known];w=[v for v in nn if v>1e-8];l=[v for v in nn if v< -1e-8]
        eq=peak=dd=0
        for x in sorted(known,key=lambda x:x[key]['exit_ms']):eq+=x[field+'_'+mode];peak=max(peak,eq);dd=max(dd,peak-eq)
        result[mode]={'net':sum(nn),'wins':len(w),'losses':len(l),'WR':len(w)/len(nn) if nn else None,'KD':len(w)/len(l) if l else None,'PF':sum(w)/-sum(l) if l else None,'mean_win':sum(w)/len(w) if w else None,'mean_loss':sum(l)/len(l) if l else None,'expectancy':sum(nn)/len(nn) if nn else None,'drawdown_case':dd,'mean_duration_low':q([x['duration_low'] for x in known]) if False else sum(x['duration_low'] for x in known)/len(known) if known else None,'mean_duration_high':sum(x['duration_high'] for x in known)/len(known) if known else None,'TP':sum(x[key]['reason']=='TP' for x in known),'SL':sum(x[key]['reason']=='SL' for x in known),'other':sum(x[key]['reason'] not in ['TP','SL'] for x in known)}
    return result
def actual(rows):
    n=[r['profit_usdt'] for r in rows];w=[v for v in n if v>0];l=[v for v in n if v<0];eq=peak=dd=0
    for r in sorted(rows,key=lambda x:x['close_ms']):eq+=r['profit_usdt'];peak=max(peak,eq);dd=max(dd,peak-eq)
    return {'n':len(rows),'net':sum(n),'gross':sum(r['gross_pnl_usdt'] for r in rows),'fees':sum(r['entry_fee']+r['exit_fee'] for r in rows),'WR':len(w)/len(n) if n else None,'wins':len(w),'losses':len(l),'PF':sum(w)/-sum(l) if l else None,'KD':len(w)/len(l) if l else None,'mean_win':sum(w)/len(w) if w else None,'mean_loss':sum(l)/len(l) if l else None,'expectancy':sum(n)/len(n) if n else None,'drawdown':dd,'mean_duration':sum(r['duration_minutes'] for r in rows)/len(rows) if rows else None}
def lower(rows,results):return aggregate(rows,results)['lower']['net']
def select(rows,models,results):
    eligible=[m for m in models if aggregate(rows,results[m['name']])['unknown']==0]
    if not eligible:return None
    return max(eligible,key=lambda m:(lower(rows,results[m['name']]),-m['tp'],-m['sl']))['name']
def main():
    rows=load('features.json');protocol=load('protocol.json');snap=json.loads(next(OUT.glob('database_snapshot*')).read_text(encoding='utf-8'));end=ms(snap['identity']['snapshot_at'])//60000*60000
    pairs=sorted(p['symbol'] for p in snap['trading_pairs']);raw={r['id']:r for r in snap['virtual_trades']};one={};five={};cached={}
    for s in pairs:
        one[s]=json.loads(gzip.decompress((OUT/f'candles/{s}_1m.json.gz').read_bytes()))['candles'];five[s]=np.array(json.loads(gzip.decompress((OUT/f'candles/{s}_5m.json.gz').read_bytes()))['candles'],dtype=float)
    for r in rows:
        r['taker_rate']=float(raw[r['id']]['taker_fee_rate']);r['current_tp_ATR_price']=abs(r['tp']-r['fill'])/r['atr_price'];r['current_sl_ATR_price']=abs(r['sl']-r['fill'])/r['atr_price']
        r['wall_level_ATR']=abs(r['wall']-r['level'])/r['atr_price'];r['mfe_ATR_lower']=r['candle_mfe_lower']*r['fill']/10000/r['atr_price'];r['mfe_ATR_upper']=r['candle_mfe_upper']*r['fill']/10000/r['atr_price'];r['mae_ATR_lower']=r['candle_mae_lower']*r['fill']/10000/r['atr_price'];r['mae_ATR_upper']=r['candle_mae_upper']*r['fill']/10000/r['atr_price']
        horizon=min(end,r['open_ms']+protocol['horizon_hours']*3600000);cached[r['id']]=[b for b in one[r['symbol']] if b[0]+60000>r['open_ms'] and b[0]+60000<=horizon]
        original=[b for b in one[r['symbol']] if b[0]<r['close_ms'] and b[0]+60000>r['open_ms']];sgn=1 if r['side']=='long' else -1
        def fav(b):return ((b[2] if sgn==1 else b[3])-r['fill'])*sgn/r['atr_price']
        def adv(b):return -((b[3] if sgn==1 else b[2])-r['fill'])*sgn/r['atr_price']
        r['mfe_time_intervals']=[[max(r['open_ms'],b[0]),min(r['close_ms'],b[0]+60000)] for b in original if fav(b)>=r['mfe_ATR_lower']-1e-8]
        r['mae_time_intervals']=[[max(r['open_ms'],b[0]),min(r['close_ms'],b[0]+60000)] for b in original if adv(b)>=r['mae_ATR_lower']-1e-8]
        # A first closed minute return is observable, but not the first tick direction.
        b=next((b for b in original if b[0]>=r['open_ms'] and b[0]+60000<=r['close_ms']),None)
        r['first_full_minute_return_ATR']=(b[4]-r['fill'])*sgn/r['atr_price'] if b else None
        r['group']='C' if r['profit_usdt']>=0 else 'B' if r['market_mfe_net_lower']>0 else 'A' if r['market_mfe_net_upper']<=0 else 'U'
    grid=[{'name':f'TP{t:g}_SL{s:g}','tp':t,'sl':s} for t in protocol['static_grid']['TP_ATR'] for s in protocol['static_grid']['SL_ATR']]
    dynamics=protocol['dynamic_hypotheses'];models=[{'name':'CURRENT'}]+grid+dynamics;results={}
    for model in models:
        results[model['name']]={r['id']:replay(r,cached[r['id']],model,min(end,r['open_ms']+protocol['horizon_hours']*3600000)) for r in rows}
        print(model['name'],'net',aggregate(rows,results[model['name']])['lower']['net'],'unknown',aggregate(rows,results[model['name']])['unknown'],flush=True)
    # Common purged split prevents even model-dependent labels crossing holdout.
    rows.sort(key=lambda r:r['open_ms']);cut=2*len(rows)//3;boundary=rows[cut]['open_ms'];dev=[];purged=[]
    for r in rows[:cut]:
        labels=[results[m['name']][r['id']] for m in models]
        if all(not x['unknown'] and x['latest_label_ms']<boundary for x in labels):dev.append(r)
        else:purged.append(r['id'])
    hold=rows[cut:];old_ids={r['id'] for r in json.loads((OUT/'inputs/prior_ATR_features.json').read_text(encoding='utf-8'))};new=[r for r in rows if r['id'] not in old_ids]
    full_best=select(rows,grid,results);dev_best=select(dev,grid,results)
    def neighbors(m):
        i=protocol['static_grid']['TP_ATR'].index(m['tp']);j=protocol['static_grid']['SL_ATR'].index(m['sl'])
        return [v for v in grid if abs(protocol['static_grid']['TP_ATR'].index(v['tp'])-i)<=1 and abs(protocol['static_grid']['SL_ATR'].index(v['sl'])-j)<=1]
    def robust_score(m):return q([lower(dev,results[v['name']])/len(dev) for v in neighbors(m)]) if dev else -1e99
    stable=max(grid,key=lambda m:(robust_score(m),lower(dev,results[m['name']])))['name']
    selections={'historical_full_best':full_best,'development_best':dev_best,'stable_development':stable}
    subsets={'all':rows,'development':dev,'holdout':hold,'new_since_prior_audit':new,'old_inspected_37':[r for r in rows if r['id'] in old_ids]}
    comparisons={m['name']:{name:aggregate(rr,results[m['name']]) for name,rr in subsets.items()} for m in models}
    pair_rows=[];pair_models={};pair_historical={}
    for s in pairs:
        rr=[r for r in rows if r['symbol']==s];train=[r for r in dev if r['symbol']==s];hh=[r for r in hold if r['symbol']==s]
        best=select(rr,grid,results) if len(rr)>=3 else None;forward=select(train,grid,results) if len(train)>=3 else dev_best
        pair_models[s]=forward;pair_historical[s]=best
        pair_rows.append({'symbol':s,'n':len(rr),'development_n':len(train),'holdout_n':len(hh),'actual':actual(rr),'current_TP_ATR_median':q([r['current_tp_ATR_price'] for r in rr]),'current_SL_ATR_median':q([r['current_sl_ATR_price'] for r in rr]),'MFE_ATR_median_lower':q([r['mfe_ATR_lower'] for r in rr]),'MAE_ATR_median_lower':q([r['mae_ATR_lower'] for r in rr]),'historical_best':best,'historical_replay':aggregate(rr,results[best]) if best else None,'historical_best_holdout_is_contaminated':aggregate(hh,results[best]) if best else None,'forward_model':forward,'forward_is_global_fallback':len(train)<3,'forward_holdout':aggregate(hh,results[forward]),'status':'Недостаточно данных для индивидуального подбора' if len(rr)<3 else 'Предварительный максимум; статистическая устойчивость не доказана'})
    tape_pair={r['id']:results[pair_models[r['symbol']]][r['id']] for r in rows}
    comparisons['PAIR_FORWARD']={name:aggregate(rr,tape_pair) for name,rr in subsets.items()}
    # Historical per-pair optimum is descriptive; never pass it off as out-of-sample.
    tape_pair_hist={r['id']:results[pair_historical[r['symbol']] or dev_best][r['id']] for r in rows}
    comparisons['PAIR_FULL_OPTIMISTIC_FIT']={name:aggregate(rr,tape_pair_hist) for name,rr in subsets.items()}
    results['PAIR_FORWARD']=tape_pair;results['PAIR_FULL_OPTIMISTIC_FIT']=tape_pair_hist
    # Fixed filters: conditional observed Entry tape, no creation of replacement signals.
    for r in rows:
        prior=[v for v in rows if v['open_ms']<r['open_ms']<v['close_ms']];r['open_positions_before']=len(prior);r['correlated_same_side_before']=False;r['max_pre_entry_correlation']=None
        ff=five[r['symbol']];cutidx=np.searchsorted(ff[:,0]+300000,r['open_ms'],side='right');a0=np.diff(np.log(ff[max(0,cutidx-289):cutidx,4]));cors=[]
        for other in prior:
            if other['side']!=r['side']:continue
            oo=five[other['symbol']];ii=np.searchsorted(oo[:,0]+300000,r['open_ms'],side='right');b0=np.diff(np.log(oo[max(0,ii-289):ii,4]));nn=min(len(a0),len(b0))
            rho=float(np.corrcoef(a0[-nn:],b0[-nn:])[0,1]) if nn>=100 and np.std(a0[-nn:])>0 and np.std(b0[-nn:])>0 else None
            if rho is not None and math.isfinite(rho):cors.append(rho)
        if cors:r['max_pre_entry_correlation']=max(cors);r['correlated_same_side_before']=max(cors)>=.7
        r['repeat_level_60min']=any(v['symbol']==r['symbol'] and v['side']==r['side'] and 0<r['open_ms']-v['open_ms']<=3600000 and abs(v['level']-r['level'])<=.1*min(v['atr_price'],r['atr_price']) for v in rows)
    filters={'ratio_ge_3':lambda r:r['wall_ratio']>=3,'ratio_ge_5':lambda r:r['wall_ratio']>=5,'wall_level_le_025ATR':lambda r:r['wall_level_ATR']<=.25,'P1_entry_le_300s':lambda r:r['p1_entry_seconds']<=300,'scale_le_15':lambda r:r['scale']<=1.5,'LONG_only':lambda r:r['side']=='long','SHORT_only':lambda r:r['side']=='short','no_repeat_60min':lambda r:not r['repeat_level_60min'],'no_correlated_same_side':lambda r:not r['correlated_same_side_before']}
    filter_results={name:{group:{'kept':actual([r for r in rr if rule(r)]),'rejected':actual([r for r in rr if not rule(r)]),'kept_ids':[r['id'] for r in rr if rule(r)]} for group,rr in subsets.items()} for name,rule in filters.items()}
    # Robustness and paired effects for frozen choices, not a second parameter grid.
    candidates=list(dict.fromkeys([full_best,dev_best,stable]+[m['name'] for m in dynamics]+['PAIR_FORWARD']))
    robustness={};rng=np.random.default_rng(20261212)
    for name in candidates:
        res=results[name];known=[r for r in rows if not res[r['id']]['unknown']];besttrade=max(known,key=lambda r:res[r['id']]['net_lower'])
        byhour=defaultdict(list)
        for r in known:byhour[r['open_ms']//3600000].append(r)
        blocks=list(byhour.values());deltas=np.array([sum(res[r['id']]['net_lower']-results['CURRENT'][r['id']]['net_lower'] for r in b) for b in blocks]);boots=[float(rng.choice(deltas,len(deltas),replace=True).sum()) for _ in range(3000)] if len(deltas) else []
        winids=[r['id'] for r in known if res[r['id']]['net_lower']>results['CURRENT'][r['id']]['net_upper']+1e-8];loseids=[r['id'] for r in known if res[r['id']]['net_upper']<results['CURRENT'][r['id']]['net_lower']-1e-8]
        robustness[name]={'remove_best_id':besttrade['id'],'without_best':aggregate([r for r in rows if r['id']!=besttrade['id']],res),'without_BTC':aggregate([r for r in rows if r['symbol']!='BTCUSDT'],res),'leave_pair_out':{s:aggregate([r for r in rows if r['symbol']!=s],res) for s in pairs},'by_scale':{'le1':aggregate([r for r in rows if r['scale']<=1],res),'gt1':aggregate([r for r in rows if r['scale']>1],res)},'cluster_delta_95':[q(boots,.025),q(boots,.975)],'hour_blocks':len(blocks),'definitely_better_ids':winids,'definitely_worse_ids':loseids,'sensitivity':{field:aggregate(rows,res,field) for field in ['net','mixed_net','taker_net','slip1_net','slip2_net']}}
    # Entry direction and recapture are measured only before original Exit.
    reach={str(a):{'definite':sum(r['mfe_ATR_lower']>=a for r in rows),'possible':sum(r['mfe_ATR_upper']>=a for r in rows)} for a in [.25,.5,.75,1,1.5,2]}
    groups={g:{'actual':actual([r for r in rows if r['group']==g]),'ids':[r['id'] for r in rows if r['group']==g]} for g in ['A','B','C','U']}
    # First +/-0.25 ATR direction: independent OHLC order envelope to original Exit.
    firsttouch={};
    for r in rows:
        rr=replay(r,[b for b in cached[r['id']] if b[0]+60000<=r['close_ms']],{'name':'FIRST_025','tp':.25,'sl':.25},r['close_ms'])
        # Partial exit minute omitted; count unresolved rather than invent its order.
        firsttouch[r['id']]=rr
    prior=load('inputs/previous_fixed_snapshot.json')['snapshot']['data']['virtual_trades'];prior=[r for r in prior if r['status']=='closed']
    union=OUT/'inputs/history_union.json';history_inventory={'closed_prior_recent_n':len(prior),'closed_prior_recent_net':sum(float(r['profit_usdt']) for r in prior),'used_for_ATR_fit':False}
    if union.exists():
        uu=json.loads(union.read_text(encoding='utf-8'));history_inventory['historical_union_count']=len(uu);history_inventory['source_sha256']=hashlib.sha256(union.read_bytes()).hexdigest()
    ss=load('summary.json');summary={'snapshot':snap['identity'],'version':snap['git_head'],'source_differences':snap['semantic_source_differences'],'actual':actual(rows),'configuration_versions':dict(Counter((json.loads(raw[r['id']]['strategy_metadata']) if isinstance(raw[r['id']]['strategy_metadata'],str) else raw[r['id']]['strategy_metadata'])['scenario']['atr_geometry']['configuration_version'] for r in rows)),'geometry_checks':ss['checks'],'failed_geometry_checks':ss['failed_checks'],'split':{'boundary':iso(boundary),'initial_development_n':cut,'development_n':len(dev),'holdout_n':len(hold),'purged_ids':purged,'new_since_prior_audit_n':len(new),'old_inspected_n':len(rows)-len(new)},'actual_subsets':{k:actual(v) for k,v in subsets.items()},'selections':selections,'grid_size':len(grid),'pairs':pair_rows,'comparisons':comparisons,'categories':groups,'reach_ATR':reach,'first_full_minute_positive':sum(r['first_full_minute_return_ATR'] is not None and r['first_full_minute_return_ATR']>0 for r in rows),'first_full_minute_n':sum(r['first_full_minute_return_ATR'] is not None for r in rows),'first_025_touch':{'favourable_definite':sum(not x['unknown'] and x['reasons']==['TP'] for x in firsttouch.values()),'adverse_definite':sum(not x['unknown'] and x['reasons']==['SL'] for x in firsttouch.values()),'ambiguous_or_unresolved':sum(x['unknown'] or len(x['reasons'])!=1 for x in firsttouch.values())},'filter_results':filter_results,'robustness':robustness,'old_history':history_inventory,'profitable_grid_cells_all':sum(comparisons[m['name']]['all']['lower']['net']>0 and comparisons[m['name']]['all']['unknown']==0 for m in grid),'profitable_grid_cells_holdout':sum(comparisons[m['name']]['holdout']['lower']['net']>0 and comparisons[m['name']]['holdout']['unknown']==0 for m in grid),'neighborhood_scores':{m['name']:{'dev_neighbor_median_expectancy':robust_score(m),'neighbors':[v['name'] for v in neighbors(m)]} for m in grid},'data_cutoff':iso(end),'extended_horizon_hours':protocol['horizon_hours']}
    save('study_features.json',rows);save('study_summary.json',summary);save('replay_results.json.gz',results);save('first_touch.json',firsttouch)
    csvrows=[]
    for m in models:
        v=comparisons[m['name']];csvrows.append({'model':m['name'],'tp_ATR':m.get('tp'),'sl_ATR':m.get('sl'),**{p+'_'+k:v[p]['lower'][k] for p in ['all','development','holdout','new_since_prior_audit'] for k in ['net','WR','PF','expectancy','drawdown_case']},'all_net_upper':v['all']['upper']['net'],'unknown':v['all']['unknown'],'ambiguous':v['all']['ambiguous']})
    with (OUT/'model_comparison.csv').open('w',encoding='utf-8-sig',newline='') as f:w=csv.DictWriter(f,fieldnames=csvrows[0]);w.writeheader();w.writerows(csvrows)
    print(json.dumps({k:summary[k] for k in ['actual','split','selections','categories','first_025_touch','profitable_grid_cells_all','profitable_grid_cells_holdout']},ensure_ascii=False,indent=2))
if __name__=='__main__':main()

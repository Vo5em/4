"""Stage1: predeclared movement analysis, no TP/SL optimization."""
from common import *
from replay import Tape
import numpy as np
import pandas as pd
def inference(group,seed):
    days=sorted(group.day.unique());d=len(days);n=len(group);rng=np.random.default_rng(seed)
    agg=group.groupby('day').agg(n=('id','size'),lo=('score_lower','sum'),hi=('score_upper','sum'),test=('score_confirmed','sum'))
    draws=rng.integers(0,d,size=(10000,d));counts=agg.n.to_numpy()[draws].sum(1)
    lower=agg.lo.to_numpy()[draws].sum(1)/counts;upper=agg.hi.to_numpy()[draws].sum(1)/counts
    score=agg.test.to_numpy();obs=abs(score.sum())
    if d<=16:signs=2*((np.arange(2**d)[:,None]>>np.arange(d))&1)-1;p=float(np.mean(abs(signs@score)>=obs-1e-12))
    else:
        signs=rng.choice([-1,1],size=(20000,d));p=float((1+np.sum(abs(signs@score)>=obs-1e-12))/(20001))
    return {'days':d,'difference_all_entries_lower':float(group.score_lower.mean()),'difference_all_entries_upper':float(group.score_upper.mean()),
        'day_bootstrap_CI_lower':float(np.quantile(lower,.025)),'day_bootstrap_CI_upper':float(np.quantile(upper,.975)),
        'day_sign_flip_p':p,'confirmed_F_first':int(sum(group.race=='F')),'confirmed_A_first':int(sum(group.race=='A')),
        'race_ambiguous_n':int(sum(group.race.str.contains(';'))),'small_sample':n<30 or d<6}
def main():
    rows=load('inputs.json');p=load('protocol.json');tape=Tape();excursions=[];features=[];times=[]
    for r in rows:
        for minutes in p['windows_minutes']:
            path=tape.path(r,open_us(r)+minutes*60000000);mf=path.excursion();ma=path.excursion(False)
            excursions.append({'id':r['id'],'symbol':r['symbol'],'side':r['side'],'opened_at':r['opened_at'],'window_minutes':minutes,
                'ATR_source':r['atr_source'],'mfe_lower_ATR':mf['lower_ATR'],'mfe_upper_ATR':mf['upper_ATR'],'mfe_exact':mf['exact'],
                'mae_lower_ATR':ma['lower_ATR'],'mae_upper_ATR':ma['upper_ATR'],'mae_exact':ma['exact'],'tail_unobserved':path.tail_unknown,'available_end_us':path.end})
            for k in p['movement_levels_ATR']:
                a,b,race=path.race(k);score={'F':1,'A':-1,'NONE':0};scores=[score[x] for x in race]
                features.append({'id':r['id'],'symbol':r['symbol'],'side':r['side'],'day':r['opened_at'][:10],'window_minutes':minutes,'level_ATR':k,
                    'F_reached_definite':a['definite'] is not None,'F_reached_possible':a['possible'] is not None or path.tail_unknown,
                    'A_reached_definite':b['definite'] is not None,'A_reached_possible':b['possible'] is not None or path.tail_unknown,
                    'F_first_definite':race==['F'],'F_first_possible':'F' in race,'A_first_definite':race==['A'],'A_first_possible':'A' in race,
                    'race':';'.join(race),'score_lower':min(scores),'score_upper':max(scores),'score_confirmed':score[race[0]] if len(race)==1 else 0})
                if minutes==120:
                    for kind,value in [('F',a),('A',b)]:
                        times.append({'id':r['id'],'symbol':r['symbol'],'side':r['side'],'level_ATR':k,'direction':kind,
                            'first_possible_seconds':(value['possible']['lo']-open_us(r))/1e6 if value['possible'] else None,
                            'first_confirmed_upper_seconds':(value['definite']['hi']-open_us(r))/1e6 if value['definite'] else None,
                            'source':value['possible']['source'] if value['possible'] else None,'right_censored_120':path.tail_unknown})
    df=pd.DataFrame(features);rates=[]
    for key,g in df.groupby(['symbol','window_minutes','level_ATR'],sort=True):
        item=dict(zip(['symbol','window_minutes','level_ATR'],key));item['n']=len(g)
        for field in ['F_reached','A_reached','F_first','A_first']:
            item[field+'_lower']=float(g[field+'_definite'].mean());item[field+'_upper']=float(g[field+'_possible'].mean())
        item['race_ambiguous_n']=int(sum(g.race.str.contains(';')));rates.append(item)
    infer=[]
    for (symbol,window),g in df[(df.level_ATR==1)&df.window_minutes.isin([30,45])].groupby(['symbol','window_minutes'],sort=True):
        seed=p['seed']+int(hashlib.sha256((symbol+str(window)).encode()).hexdigest()[:6],16)
        infer.append({'symbol':symbol,'window_minutes':int(window),'n':len(g),**inference(g,seed)})
    ordered=sorted(enumerate(infer),key=lambda x:x[1]['day_sign_flip_p']);running=1
    for rank in range(len(ordered)-1,-1,-1):
        i,x=ordered[rank];running=min(running,x['day_sign_flip_p']*len(ordered)/(rank+1));infer[i]['BH_q_30tests']=running
    for x in infer:x['directional_evidence']=not x['small_sample'] and x['day_bootstrap_CI_lower']>0 and x['BH_q_30tests']<.05
    # All840 movement comparisons are exploratory, separate from the primary
    # predeclared1ATR30/45min tests. Do not select a threshold by its raw p-value.
    exploratory=[];sign_cache={}
    for (symbol,window,k),g in df.groupby(['symbol','window_minutes','level_ATR'],sort=True):
        agg=g.groupby('day').score_confirmed.sum().to_numpy();nd=len(agg)
        if nd not in sign_cache:
            if nd<=16:sign_cache[nd]=(2*((np.arange(2**nd)[:,None]>>np.arange(nd))&1)-1).astype(np.int8)
            else:sign_cache[nd]=np.random.default_rng(p['seed']+nd).choice(np.array([-1,1],dtype=np.int8),size=(20000,nd))
        permutations=abs(sign_cache[nd]@agg);raw_p=float(np.mean(permutations>=abs(agg.sum())-1e-12)) if nd<=16 else float((1+sum(permutations>=abs(agg.sum())-1e-12))/20001)
        exploratory.append({'symbol':symbol,'window_minutes':int(window),'level_ATR':float(k),'n':len(g),'days':nd,'F_first_definite':int(g.F_first_definite.sum()),'A_first_definite':int(g.A_first_definite.sum()),'p_day_sign_flip':raw_p})
    order=sorted(range(len(exploratory)),key=lambda i:exploratory[i]['p_day_sign_flip']);running=1
    for rank in range(len(order)-1,-1,-1):
        i=order[rank];running=min(running,exploratory[i]['p_day_sign_flip']*len(order)/(rank+1));exploratory[i]['BH_q_all840']=running
    increments=[]
    rr=pd.DataFrame(rates)
    for (symbol,k),g in rr.groupby(['symbol','level_ATR']):
        by={int(r['window_minutes']):r for r in g.to_dict('records')}
        for start,end in [(30,45),(45,60),(60,120)]:
            a,b=by[start],by[end];lo=max(0,b['F_reached_lower']-a['F_reached_upper']);hi=max(0,b['F_reached_upper']-a['F_reached_lower'])
            increments.append({'symbol':symbol,'level_ATR':k,'from_minutes':start,'to_minutes':end,'new_F_reach_all_entries_lower':lo,'new_F_reach_all_entries_upper':hi,
                'conditional_remaining_lower':lo/(1-a['F_reached_lower']) if a['F_reached_lower']<1 else None,
                'conditional_remaining_upper':min(1,hi/(1-a['F_reached_upper'])) if a['F_reached_upper']<1 else None})
    side_rates=[]
    for (symbol,side,window),g in df[(df.level_ATR==1)&df.window_minutes.isin([30,45])].groupby(['symbol','side','window_minutes']):
        side_rates.append({'symbol':symbol,'side':side,'window_minutes':int(window),'n':len(g),'F_reach_lower':float(g.F_reached_definite.mean()),'A_reach_lower':float(g.A_reached_definite.mean()),'F_first_lower':float(g.F_first_definite.mean()),'A_first_lower':float(g.A_first_definite.mean())})
    csvsave('excursions.csv',excursions);csvsave('movement_trade_windows.csv',features);csvsave('first_passage_times.csv',times);csvsave('movement_rates.csv',rates);csvsave('edge_inference.csv',infer);save('edge_inference.json',infer);csvsave('new_favorable_levels.csv',increments);csvsave('long_short_movement.csv',side_rates);csvsave('exploratory_sign_flip.csv',exploratory)
    save('stage1_summary.json',{'n':533,'excursion_rows':len(excursions),'barrier_window_rows':len(features),'primary30_evidence_pairs':[x['symbol'] for x in infer if x['window_minutes']==30 and x['directional_evidence']],
        'secondary45_evidence_pairs':[x['symbol'] for x in infer if x['window_minutes']==45 and x['directional_evidence']],'note':'Day-block conditional orientation evidence, not proof vs random Entry times; no TP/SL fitting executed in stage1.'})
    print(json.dumps(load('stage1_summary.json')))
if __name__=='__main__':main()

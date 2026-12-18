from common import *
import collections
import numpy as np
from engine import metrics as original_metrics
def stats(rows,results):
    rows=sorted(rows,key=lambda r:(open_us(r),r['id']));m=original_metrics(rows,results)
    m['no_candidate_n']=sum(results[r['id']].get('no_candidate',False) for r in rows)
    m['unknown_market_n']=m['unknown']-m['no_candidate_n']
    m['full_net_lower']=m['lower']['net'] if m['unknown']==0 else None;m['full_net_upper']=m['upper']['net'] if m['unknown']==0 else None
    counts={}
    for window in [30,45]:
        lo={'TP':0,'SL':0,'OPEN':0};hi={'TP':0,'SL':0,'OPEN':0}
        for r in rows:
            v=results[r['id']];end=open_us(r)+window*60000000
            if v.get('no_candidate'):continue
            for reason in ['TP','SL']:
                events=[e for e in v['outcomes'] if e['reason']==reason]
                hi[reason]+=int(any(e['event']['possible']['lo']<end for e in events))
                lo[reason]+=int(not v['unknown'] and len(events)==len(v['outcomes']) and bool(events) and all(e['event']['definite'] and e['event']['definite']['hi']<end for e in events))
            firsts=[v[k] for k in ['first_TP','first_SL']]
            any_possible=any(e['possible'] and e['possible']['lo']<end for e in firsts)
            any_definite=any(e['definite'] and e['definite']['hi']<end for e in firsts)
            observed=v['data_end_us']>=end
            lo['OPEN']+=int(not any_possible and observed);hi['OPEN']+=int(not any_definite)
            if not observed and not any_definite:
                hi['TP']+=int(not any(e['event']['possible']['lo']<end for e in v['outcomes'] if e['reason']=='TP'))
                hi['SL']+=int(not any(e['event']['possible']['lo']<end for e in v['outcomes'] if e['reason']=='SL'))
        counts[str(window)]={'lower':lo,'upper':hi,'denominator':len(rows)}
    m['windows']=counts
    for mode in ['lower','upper']:
        known=[(r,results[r['id']]) for r in rows if not results[r['id']]['unknown']]
        chosen=[(r,v,(min if mode=='lower' else max)(v['outcomes'],key=lambda e:e['net'])) for r,v in known]
        pnl=[e['net'] for r,v,e in chosen];positive=sorted([x for x in pnl if x>0],reverse=True);days=collections.defaultdict(float);streak=maxstreak=0;duration=[];fast=late=0
        for r,v,e in chosen:
            days[r['opened_at'][:10]]+=e['net'];streak=streak+1 if e['net']<0 else 0;maxstreak=max(maxstreak,streak)
            at=(e['event']['definite'] or e['event']['possible'])['hi'];duration.append((at-open_us(r))/1e6)
            if at<open_us(r)+45*60000000:fast+=e['net']
            else:late+=e['net']
        extra={'without_best_trade_net':sum(pnl)-max(pnl,default=0),'without_top3_positive_net':sum(pnl)-sum(positive[:3]),
            'top3_share_positive':sum(positive[:3])/sum(positive) if positive else None,'profitable_days':sum(x>0 for x in days.values()),'losing_days':sum(x<0 for x in days.values()),'max_losing_streak':maxstreak,
            'median_duration_seconds':float(np.median(duration)) if duration else None,'max_duration_seconds':max(duration,default=None),
            'fast45_net_known':fast,'late45_net_known':late,'day_net':dict(days),
            'extra_bps_each_side':{str(bp):sum(e['net']-r['notional']*(1+e['price']/r['fill'])*bp/10000 for r,v,e in chosen) for bp in [1,2]},
            'unknown_planned_SL_risk':sum(-net(r,v['sl_price']) for r in rows if (v:=results[r['id']])['unknown'] and v.get('sl_price') is not None)}
        m[mode].update(extra)
    return m
def annotated(path,cfg):
    value=path.outcome(*cfg);value['data_end_us']=path.end;return value
def no_candidate(r,end):return {'id':r['id'],'unknown':True,'no_candidate':True,'ambiguous':False,'outcomes':[],'lower':None,'upper':None,'latest_us':end,'data_end_us':end}

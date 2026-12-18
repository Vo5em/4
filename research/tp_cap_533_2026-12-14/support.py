"""Research-only adapter to the already checked full-history price paths."""
from pathlib import Path
from datetime import datetime,timezone
from decimal import Decimal,ROUND_FLOOR,ROUND_CEILING
import json,gzip,sys,csv,hashlib,math
import numpy as np
ROOT=Path(__file__).resolve().parents[2];SOURCE=ROOT/'research/short_edge_533_2026-12-13'
sys.path.insert(0,str(SOURCE))
from common import open_us,DAY_US,net,prices as original_prices
from replay import Tape
from metrics import stats as previous_stats,no_candidate
OUT=Path(__file__).resolve().parent
def read(p):return json.loads(Path(p).read_text(encoding='utf-8-sig'))
def load(n):return read(OUT/n)
def save(n,x):
    raw=json.dumps(x,ensure_ascii=False,indent=2,allow_nan=False).encode();(OUT/n).write_bytes(gzip.compress(raw) if n.endswith('.gz') else raw)
def csvsave(n,rows,fields=None):
    with (OUT/n).open('w',encoding='utf-8-sig',newline='') as f:w=csv.DictWriter(f,fieldnames=fields or list(rows[0]));w.writeheader();w.writerows(rows)
def sha(p):return hashlib.sha256(Path(p).read_bytes()).hexdigest()
def cap_prices(r,k_tp,k_sl,cap,model):
    """Keep old outward ATR rounding; clamp to the inner cap tick only in dynamic."""
    T,S=original_prices(r,k_tp,k_sl);e=Decimal(str(r['fill']));tick=Decimal(str(r['tick']));dist=e*Decimal(str(cap))/10000
    if model=='dynamic':
        if r['side']=='long':T=min(Decimal(str(T)),((e+dist)/tick).to_integral_value(rounding=ROUND_FLOOR)*tick)
        else:T=max(Decimal(str(T)),((e-dist)/tick).to_integral_value(rounding=ROUND_CEILING)*tick)
    else:T=Decimal(str(T))
    actual=abs(T-e)/e*10000
    valid=T>e if r['side']=='long' else 0<T<e
    raw=min(Decimal(str(k_tp))*Decimal(str(r['atr_price'])),dist) if model=='dynamic' else Decimal(str(k_tp))*Decimal(str(r['atr_price']))
    raw_target=e+raw if r['side']=='long' else e-raw
    nominal_round=(raw_target/tick).to_integral_value(rounding=ROUND_CEILING if r['side']=='long' else ROUND_FLOOR)*tick
    return {'TP':float(T),'SL':S,'actual_TP_bps':float(actual),'cap_ok':bool(valid and actual<=Decimal(str(cap))),
        'binding':model=='dynamic' and Decimal(str(k_tp))*Decimal(str(r['atr_price']))>=dist,
        'inner_tick_adjusted':model=='dynamic' and nominal_round!=T}
def outcome_at_prices(path,T,S):
    """Same conservative first-passage semantics as the checked source engine."""
    a=path.first(T,True);b=path.first(S,False);ap,ad=a['possible'],a['definite'];bp,bd=b['possible'],b['definite']
    can_t=ap is not None and (bd is None or ap['lo']<=bd['hi']);can_s=bp is not None and (ad is None or bp['lo']<=ad['hi'])
    if ad and ad['at_open'] and bp and bp['lo']>=ad['lo']:can_s=False
    if bd and bd['at_open'] and ap and ap['lo']>=bd['lo']:can_t=False
    outcomes=[]
    for okay,reason,price,event in [(can_t,'TP',T,a),(can_s,'SL',S,b)]:
        if okay:
            p=event['possible']['print_price'];outcomes.append({'reason':reason,'price':price,'net':net(path.r,price),'event':event,
                'first_print_net':net(path.r,p) if p is not None and event['possible']==event['definite'] else None})
    known=ad is not None or bd is not None
    return {'id':path.r['id'],'tp_price':T,'sl_price':S,'unknown':not known,'ambiguous':len(outcomes)>1,'outcomes':outcomes,
        'lower':min((e['net'] for e in outcomes),default=None),'upper':max((e['net'] for e in outcomes),default=None),
        'latest_us':int(max(((e['event']['definite']or e['event']['possible'])['hi'] for e in outcomes),default=path.end)),
        'print_resolved':known and len(outcomes)==1 and outcomes[0]['first_print_net'] is not None,'first_TP':a,'first_SL':b,'data_end_us':path.end}
def replay(rows,paths,cfg,cap,model):
    out={}
    for r in rows:
        p=cap_prices(r,*cfg,cap,model);v=outcome_at_prices(paths[r['id']],p['TP'],p['SL']);v['cap_geometry']=p;out[r['id']]=v
    return out
def stats(rows,results):
    m=previous_stats(rows,results)
    for window in [15,30,45]:
        lower=upper=0
        for r in rows:
            v=results[r['id']]
            if v.get('no_candidate'):continue
            cut=open_us(r)+window*60000000
            lower+=int(not v['unknown'] and all((e['event']['definite']or e['event']['possible'])['hi']<cut for e in v['outcomes']))
            upper+=int(any(e['event']['possible']['lo']<cut for e in v['outcomes']))
        m['closed_'+str(window)]={'lower':lower,'upper':upper,'denominator':len(rows)}
    for mode in ['lower','upper']:
        wins_total=0.;wins_by={15:0.,30:0.,45:0.};net_by={15:0.,30:0.,45:0.};late_count=0;tp=sl=0
        for r in rows:
            v=results[r['id']]
            if v['unknown']:continue
            e=(min if mode=='lower' else max)(v['outcomes'],key=lambda x:x['net']);at=(e['event']['definite']or e['event']['possible'])['hi'];positive=max(0,e['net']);wins_total+=positive
            for window in [15,30,45]:
                if at<open_us(r)+window*60000000:wins_by[window]+=positive;net_by[window]+=e['net']
            late_count+=int(at>=open_us(r)+45*60000000);tp+=int(e['reason']=='TP');sl+=int(e['reason']=='SL')
        m[mode]['TP']=tp;m[mode]['SL']=sl;m[mode]['after45_count']=late_count
        m[mode]['net_early']= {str(k):v for k,v in net_by.items()}
        m[mode]['positive_profit_share']={str(k):v/wins_total if wins_total else None for k,v in wins_by.items()}
        m[mode]['positive_profit_share_late45']=1-wins_by[45]/wins_total if wins_total else None
    return m

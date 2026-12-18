"""Research-only adapter; source data and production remain unchanged."""
from pathlib import Path
from datetime import datetime,timezone
import json,gzip,sys,csv,hashlib,math
import numpy as np
ROOT=Path(__file__).resolve().parents[2];PREVIOUS=ROOT/'research/tp_cap_533_2026-12-14'
sys.path.insert(0,str(PREVIOUS))
from support import Tape,open_us,net,cap_prices,outcome_at_prices,stats as source_stats,no_candidate,sha
OUT=Path(__file__).resolve().parent
def read(p):return json.loads(Path(p).read_text(encoding='utf-8-sig'))
def load(n):return read(OUT/n)
def save(n,x):
    raw=json.dumps(x,ensure_ascii=False,indent=2,allow_nan=False).encode();(OUT/n).write_bytes(gzip.compress(raw) if n.endswith('.gz') else raw)
def csvsave(n,rows,fields=None):
    with (OUT/n).open('w',encoding='utf-8-sig',newline='') as f:w=csv.DictWriter(f,fieldnames=fields or list(rows[0]));w.writeheader();w.writerows(rows)
def kd(w,l,n):return None if n==0 else 'infinity' if l==0 and w>0 else w/l if l else None
def stats(rows,results):
    m=source_stats(rows,results)
    for mode in ['lower','upper']:
        part=m[mode];part['KD']=kd(part['wins'],part['losses'],m['known'])
        if m['known']==0:
            for key in ['net','WR','mean_net','PF','drawdown_entry_order','without_best_trade_net','without_top3_positive_net']:part[key]=None
        stress={}
        for bp in [1,2]:
            pnl=[]
            for r in rows:
                v=results[r['id']]
                if v['unknown']:continue
                e=(min if mode=='lower' else max)(v['outcomes'],key=lambda x:x['net']);pnl.append(e['net']-r['notional']*(1+e['price']/r['fill'])*bp/10000)
            w=sum(x>1e-10 for x in pnl);l=sum(x< -1e-10 for x in pnl);stress[str(bp)]={'Net':sum(pnl) if pnl else None,'wins':w,'losses':l,'KD':kd(w,l,len(pnl)),'WR':w/len(pnl) if pnl else None}
        part['cost_stress']=stress
    if not rows:m['full_net_lower']=None;m['full_net_upper']=None
    return m
def required(m,risk,min_tp,max_tp):
    l=m['lower'];return m['n']>0 and m['known']==m['n'] and l['wins']>l['losses'] and l['WR']>.5 and l['net']>0 and risk<=30+1e-9 and min_tp>1e-10 and max_tp<=150+1e-10
def replay(rows,paths,cfg):
    out={}
    for r in rows:
        g=cap_prices(r,*cfg,150,'dynamic');v=outcome_at_prices(paths[r['id']],g['TP'],g['SL']);v['cap_geometry']=g;out[r['id']]=v
    return out

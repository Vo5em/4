"""Frozen independent-axis search, with robust and <=$30 SL controls."""
from pathlib import Path
import json,gzip,csv,math
import numpy as np
from engine30 import OUT,OLD,Tape,Path30,metrics,prices,net
from acquire_tapes import open_us
def read(p):return json.loads(p.read_text(encoding='utf-8-sig'))
def save(n,x):
    raw=json.dumps(x,ensure_ascii=False,indent=2,allow_nan=False).encode()
    (OUT/n).write_bytes(gzip.compress(raw) if n.endswith('.gz') else raw)
def csvsave(n,rows):
    with (OUT/n).open('w',encoding='utf-8-sig',newline='') as f:
        w=csv.DictWriter(f,fieldnames=list(rows[0]));w.writeheader();w.writerows(rows)

def main():
    rows=sorted(read(OUT/'inputs.json'),key=lambda r:(open_us(r),r['id']));protocol=read(OUT/'protocol.json')
    quotes={int(k):v for k,v in read(OUT/'timeout_prices.json').items()};tape=Tape()
    paths={r['id']:Path30(tape,r,quotes.get(r['id'])) for r in rows}
    current=read(OUT/'current_configuration.json')['pairs'];old={r['symbol']:(r['k_tp'],r['k_sl']) for r in read(OLD/'pair_configuration.json')}
    pairs=[];outcomes={m:{} for m in ['current','old48_coefficients','optimized','robust','risk30','forward','complete_only','point_only']};scans=[]
    for symbol in sorted(current):
        rr=[r for r in rows if r['symbol']==symbol];split=int(len(rr)*.7);hold=rr[split:];boundary=open_us(hold[0]);early=rr[:split]
        train=[r for r in early if max(paths[r['id']].deadline,quotes.get(r['id'],{}).get('us',paths[r['id']].deadline))<boundary]
        purged=[r['id'] for r in early if r not in train];can_train=len(train)>=3 and len(hold)>=3
        cfgcurrent=tuple(map(float,current[symbol]));cfgold=old[symbol];evaluated={}
        def result(cfg):return {r['id']:paths[r['id']].outcome(*cfg) for r in rr}
        def evaluate(cfg,stage):
            cfg=tuple(round(x,8) for x in cfg)
            if cfg in evaluated:return evaluated[cfg]
            values=result(cfg);m=metrics(rr,values);tm=metrics(train,values) if can_train else None
            risk=max(-net(r,prices(r,*cfg)[1]) for r in rr)
            record={'cfg':cfg,'metrics':m,'train_metrics':tm,'max_SL_net_loss':risk}
            evaluated[cfg]=record
            scans.append({'symbol':symbol,'stage':stage,'k_tp':cfg[0],'k_sl':cfg[1],'n':len(rr),'unknown_n':m['unknown_n'],'ambiguous_n':m['ambiguous_n'],
                'net_lower':m['lower']['net'],'net_upper':m['upper']['net'],'trim_top3_lower':m['lower']['without_top3_positive_net'],'max_SL_net_loss':risk,
                'train_n':len(train),'train_lower_net':tm['lower']['net'] if tm else None})
            return record
        axis=protocol['coefficients'];coarse={(a,b) for a in axis for b in axis};full_coarse=coarse|{cfgcurrent,cfgold}
        for cfg in sorted(full_coarse):evaluate(cfg,'coarse')
        def select(kind,configs):
            candidates=[evaluated[c] for c in configs]
            if kind=='forward':candidates=[x for x in candidates if x['train_metrics'] and not x['train_metrics']['unbounded_n']]
            else:candidates=[x for x in candidates if not x['metrics']['unbounded_n']]
            if kind=='risk30':candidates=[x for x in candidates if x['max_SL_net_loss']<=30+1e-9]
            if kind=='complete_only':candidates=[x for x in candidates if x['metrics']['unknown_n']==0]
            if kind=='point_only':candidates=[x for x in candidates if x['metrics']['unknown_n']==0 and x['metrics']['ambiguous_n']==0]
            key='without_top3_positive_net' if kind=='robust' else 'net'
            return max(candidates,key=lambda x:((x['train_metrics'] if kind=='forward' else x['metrics'])['lower'][key],-x['cfg'][0],-x['cfg'][1])) if candidates else None
        selected={}
        for kind in ['optimized','robust','risk30','complete_only','point_only','forward']:
            if kind=='forward' and not can_train:continue
            domain=coarse if kind=='forward' else full_coarse
            first=select(kind,domain)
            if not first:continue
            center=first['cfg'];local={(round(center[0]*i,8),round(center[1]*j,8)) for i in protocol['refinement_multipliers'] for j in protocol['refinement_multipliers']}
            for cfg in sorted(local):evaluate(cfg,kind+'_local')
            selected[kind]=select(kind,domain|local)
        # Cross-check every explored candidate for full-sample objectives.
        # The train-only winner retains its own predeclared train search domain.
        for kind in ['optimized','robust','risk30','complete_only','point_only']:
            winner=select(kind,set(evaluated))
            if winner:selected[kind]=winner
        selected['current']=evaluated[cfgcurrent];selected['old48_coefficients']=evaluated[cfgold]
        if 'forward' not in selected:selected['forward']=evaluated[cfgcurrent]
        item={'symbol':symbol,'n':len(rr),'train_n':len(train),'late_n':len(hold),'purged_ids':purged,'late_ids':[r['id'] for r in hold],
            'forward_individual_fit':can_train,'small_sample':len(rr)<30 or len(train)<10 or len(hold)<5,'models':{},'neighbors':{}}
        for kind,selection in selected.items():
            cfg=selection['cfg'];values=result(cfg);outcomes[kind].update(values)
            item['models'][kind]={'config':cfg,'metrics':selection['metrics'],'max_SL_net_loss':selection['max_SL_net_loss'],
                'late_metrics':metrics(hold,values),'train_metrics':selection['train_metrics'],
                'boundary':cfg[0]<=min(axis) or cfg[0]>=max(axis) or cfg[1]<=min(axis) or cfg[1]>=max(axis)}
            if kind in ['optimized','robust','risk30']:
                ns=[]
                for i,j in [(.9,1),(1.1,1),(1,.9),(1,1.1),(.9,.9),(1.1,1.1)]:
                    nc=(round(cfg[0]*i,8),round(cfg[1]*j,8));nv=result(nc);ns.append({'config':nc,'metrics':metrics(rr,nv)})
                item['neighbors'][kind]=ns
        pairs.append(item)
        print(symbol,len(rr),'best',selected['optimized']['cfg'],selected['optimized']['metrics']['lower']['net'],'unknown',selected['optimized']['metrics']['unknown_n'],flush=True)
    summary={m:metrics(rows,values) for m,values in outcomes.items() if len(values)==533}
    late=[r for r in rows if next(p for p in pairs if p['symbol']==r['symbol'])['forward_individual_fit'] and r['id'] in next(p for p in pairs if p['symbol']==r['symbol'])['late_ids']]
    summary['forward_late']=metrics(late,outcomes['forward']);summary['current_same_late']=metrics(late,outcomes['current'])
    save('results.json',{'summary':summary,'pairs':pairs,'training_late_ids':[r['id'] for r in late]});save('selected_outcomes.json.gz',outcomes)
    csvsave('search_records.csv',scans)
    save('search_records.json.gz',scans)
    print(json.dumps({m:{'n':v['n'],'lower':v['lower']['net'],'upper':v['upper']['net'],'unknown':v['unknown_n'],'TIME30':v['lower']['TIME30']} for m,v in summary.items()}),flush=True)
if __name__=='__main__':main()

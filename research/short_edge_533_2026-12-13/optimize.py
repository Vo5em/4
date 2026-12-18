"""Independent TP/SL axes; final full-sample goals and strictly train-only fits."""
from common import *
from replay import Tape
from metrics import stats,annotated,no_candidate
import numpy as np
def main():
    rows=sorted(load('inputs.json'),key=lambda r:(open_us(r),r['id']));protocol=load('protocol.json');tape=Tape();paths={r['id']:tape.path(r) for r in rows}
    old={x['symbol']:(x['k_tp'],x['k_sl']) for x in read(OLD/'pair_configuration.json')};current=load('current_configuration.json')['pairs']
    models=['A','B','C','A_RISK30'];out={m:{} for m in ['current','old48']+models+['train_'+m for m in models]};pairs=[];scans=[]
    for symbol in sorted(current):
        rr=[r for r in rows if r['symbol']==symbol];split=int(.7*len(rr));hold=rr[split:];boundary=open_us(hold[0]);train=[r for r in rr[:split] if open_us(r)+120*60000000<boundary];purge=[r['id'] for r in rr[:split] if r not in train]
        tp={r['id']:tape.path(r,boundary-1) for r in train};can_train=len(train)>=3 and len(hold)>=3
        records={};config_current=tuple(map(float,current[symbol]));config_old=tuple(old[symbol]);coarse={(a,b) for a in protocol['coefficients'] for b in protocol['coefficients']}
        def result(sample,cfg,paths0):return {r['id']:annotated(paths0[r['id']],cfg) for r in sample}
        def evaluate(cfg,scope,stage):
            cfg=tuple(round(x,8) for x in cfg);key=(scope,cfg)
            if key in records:return records[key]
            sample=rr if scope=='full' else train;pp=paths if scope=='full' else tp;values=result(sample,cfg,pp);m=stats(sample,values)
            try:
                risk=max(-net(r,prices(r,*cfg)[1]) for r in sample);min_tp=min(net(r,prices(r,*cfg)[0]) for r in sample)
            except ValueError:risk=1e30;min_tp=-1e30
            record={'cfg':cfg,'metrics':m,'risk':risk,'min_tp_net':min_tp};records[key]=record
            scans.append({'symbol':symbol,'scope':scope,'stage':stage,'k_tp':cfg[0],'k_sl':cfg[1],'n':len(sample),'known':m['known'],'unknown':m['unknown'],'ambiguous':m['ambiguous'],
                'net_known_lower':m['lower']['net'],'net_known_upper':m['upper']['net'],'trim_top3_lower':m['lower']['without_top3_positive_net'],'max_SL_net_loss':risk,'min_TP_net':min_tp,
                'TP30_definite':m['windows']['30']['lower']['TP'],'TP45_definite':m['windows']['45']['lower']['TP']})
            return record
        def choose(kind,scope,domain):
            available=[records[(scope,c)] for c in domain];available=[x for x in available if x['metrics']['unknown']==0 and x['min_tp_net']>1e-10]
            if kind!='A':available=[x for x in available if x['risk']<=30+1e-9]
            if kind in ['B','C']:available=[x for x in available if x['metrics']['lower']['net']>0]
            if kind in ['B','C']:available=[x for x in available if x['metrics']['lower']['without_top3_positive_net']>0]
            def score(x):
                m=x['metrics'];lo=m['lower'];main=(lo['net'],) if kind in ['A','A_RISK30'] else (lo['without_top3_positive_net'],) if kind=='B' else (m['windows']['30']['lower']['TP'],m['windows']['45']['lower']['TP'],lo['without_top3_positive_net'])
                return (*main,-x['cfg'][0],-x['cfg'][1])
            return max(available,key=score) if available else None
        selected={};selected_train={}
        for scope in ['full','train']:
            if scope=='train' and not can_train:continue
            domain=coarse|{config_current,config_old} if scope=='full' else set(coarse)
            for cfg in sorted(domain):evaluate(cfg,scope,'coarse')
            locals_union=set()
            for kind in models:
                center=choose(kind,scope,domain)
                if center:
                    local={(round(center['cfg'][0]*a,8),round(center['cfg'][1]*b,8)) for a in protocol['refinement_multipliers'] for b in protocol['refinement_multipliers']};locals_union|=local
                    for cfg in sorted(local):evaluate(cfg,scope,kind+'_local')
            domain|=locals_union
            for kind in models:(selected if scope=='full' else selected_train)[kind]=choose(kind,scope,domain)
        pair={'symbol':symbol,'n':len(rr),'train_n':len(train),'late_n':len(hold),'purged_ids':purge,'late_ids':[r['id'] for r in hold],'train_ids':[r['id'] for r in train],'train_cut_us':boundary-1,'small_sample':len(rr)<30 or len(train)<20 or len(hold)<10,'models':{},'validation':{},'neighbors':{}}
        for kind,cfg in [('current',config_current),('old48',config_old)]:
            v=result(rr,cfg,paths);out[kind].update(v);pair['models'][kind]={'config':cfg,'metrics':stats(rr,v),'risk':max(-net(r,prices(r,*cfg)[1]) for r in rr)}
        for kind in models:
            choice=selected.get(kind);train_choice=selected_train.get(kind)
            if choice:
                cfg=choice['cfg'];v=result(rr,cfg,paths);out[kind].update(v);pair['models'][kind]={'config':cfg,'metrics':choice['metrics'],'risk':choice['risk'],'min_TP_net':choice['min_tp_net']}
                neighbors=[]
                for a in [.9,1,1.1]:
                    for b in [.9,1,1.1]:
                        if a==b==1:continue
                        nc=(round(cfg[0]*a,8),round(cfg[1]*b,8));nv=result(rr,nc,paths)
                        neighbors.append({'config':nc,'metrics':stats(rr,nv),'risk':max(-net(r,prices(r,*nc)[1]) for r in rr),'min_TP_net':min(net(r,prices(r,*nc)[0]) for r in rr)})
                pair['neighbors'][kind]=neighbors
            else:
                pair['models'][kind]=None;out[kind].update({r['id']:no_candidate(r,paths[r['id']].end) for r in rr})
            if train_choice:
                cfg=train_choice['cfg'];v=result(rr,cfg,paths);out['train_'+kind].update(v)
                pair['validation'][kind]={'config':cfg,'training_metrics':train_choice['metrics'],'training_risk':train_choice['risk'],
                    'late_metrics':stats(hold,v),'late_risk':max(-net(r,prices(r,*cfg)[1]) for r in hold),
                    'late_current':stats(hold,out['current']),'full_fit_on_late_in_sample':stats(hold,out[kind])}
            else:
                pair['validation'][kind]=None;out['train_'+kind].update({r['id']:no_candidate(r,paths[r['id']].end) for r in rr})
        pairs.append(pair);print(symbol,'N',len(rr),'A/B/C',[pair['models'][k]['config'] if pair['models'][k] else None for k in ['A','B','C']],flush=True)
    summary={k:stats(rows,v) for k,v in out.items() if not k.startswith('train_')}
    for kind in models:
        late=[r for r in rows if r['id'] in next(p for p in pairs if p['symbol']==r['symbol'])['late_ids']]
        summary['late_'+kind]=stats(late,out['train_'+kind]);selected_late=[r for r in late if not out['train_'+kind][r['id']].get('no_candidate')]
        summary['late_'+kind+'_current_matched_configured']=stats(selected_late,out['current'])
    save('results.json',{'summary':summary,'pairs':pairs});save('selected_outcomes.json.gz',out);csvsave('search_records.csv',scans);save('search_records.json.gz',scans)
    print(json.dumps({k:{'n':v['n'],'known':v['known'],'no_config':v['no_candidate_n'],'net_known':v['lower']['net'],'full_net':v['full_net_lower']} for k,v in summary.items()}),flush=True)
if __name__=='__main__':main()

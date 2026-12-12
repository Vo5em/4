"""Max SUM Net, never WR. Two fee conventions, independent pair fitting."""
from pathlib import Path
from collections import defaultdict,Counter
import json,gzip,math,csv
import numpy as np
from passage import Tape,net,ms,iso_us
OUT=Path(__file__).resolve().parent
def load(name):return json.loads((OUT/name).read_text(encoding='utf-8'))
def save(name,d):
    raw=json.dumps(d,ensure_ascii=False,indent=2,allow_nan=False).encode()
    if str(name).endswith('.gz'):(OUT/name).write_bytes(gzip.compress(raw))
    else:(OUT/name).write_bytes(raw)
def summary(rows,result,fee,flat=False,printed=False):
    tag=('f4' if fee==4 else 'f72')+('_flat' if flat else '_print' if printed else '')
    values=[result[r['id']] for r in rows];known=[x for x in values if not x['unknown'] and x.get(tag+'_lower') is not None and (not printed or x['print_fill_resolved'])]
    d={'n':len(rows),'known':len(known),'unknown':sum(x['unknown'] for x in values),'print_unconfirmed':len(rows)-len(known) if printed else None,'ambiguous':sum(x['ambiguous'] for x in known),'unambiguous_fraction':sum(not x['ambiguous'] for x in known)/len(rows) if rows else None,'public_print_first_n':sum(x['print_fill_resolved'] for x in known)}
    byid={r['id']:r for r in rows}
    for mode in ['lower','upper']:
        nn=[x[tag+'_'+mode] for x in known];w=[v for v in nn if v>1e-10];l=[v for v in nn if v< -1e-10];equity=peak=dd=0;events=[];chosen=[]
        for x in known:
            v=min(x['outcomes'],key=lambda t:t[tag] if t[tag] is not None else math.inf) if mode=='lower' else max(x['outcomes'],key=lambda t:t[tag] if t[tag] is not None else -math.inf)
            at=(v['event']['definite'] or v['event']['possible'])['hi']/1000;events.append((at,x[tag+'_'+mode]));chosen.append(v)
        for at,pnl in sorted(events):equity+=pnl;peak=max(peak,equity);dd=max(dd,peak-equity)
        d[mode]={'net':sum(nn),'PF':sum(w)/-sum(l) if l else None,'expectancy':sum(nn)/len(nn) if nn else None,'WR':len(w)/len(nn) if nn else None,'wins':len(w),'losses':len(l),'mean_win':sum(w)/len(w) if w else None,'mean_loss':sum(l)/len(l) if l else None,'drawdown_case':dd,'TP':sum(x['reason']=='TP' for x in chosen),'SL':sum(x['reason']=='SL' for x in chosen),'duration_minutes_low':sum(max(0,(x['event']['possible']['lo']/1000-byid[z['id']]['open_ms'])/60000) for z,x in zip(known,chosen))/len(known) if known else None,'duration_minutes_high':sum(max(0,((x['event']['definite'] or x['event']['possible'])['hi']/1000-byid[z['id']]['open_ms'])/60000) for z,x in zip(known,chosen))/len(known) if known else None}
    return d
class Fit:
    def __init__(self,rows,paths,protocol):self.rows=rows;self.paths=paths;self.p=protocol;self.cache={};self.scans=[];self.coarse=[(a,b) for a in protocol['coarse_coefficients_independent_axes'] for b in protocol['coarse_coefficients_independent_axes']]
    def result(self,rows,cfg):
        ans={}
        for r in rows:
            key=(r['id'],cfg)
            if key not in self.cache:self.cache[key]=self.paths[r['id']].outcome(*cfg)
            ans[r['id']]=self.cache[key]
        return ans
    def fit(self,rows,fee,scope,flat=False,mode='lower'):
        if not rows:return None
        def rank(configs,stage):
            records=[]
            for cfg in configs:
                result=self.result(rows,cfg);s=summary(rows,result,fee,flat=flat);records.append((cfg,s))
                scan={'scope':scope,'fee':fee,'flat':flat,'mode':mode,'stage':stage,'tp':cfg[0],'sl':cfg[1],'n':s['n'],'known':s['known'],'unknown':s['unknown'],'ambiguous':s['ambiguous'],'unambiguous_fraction':s['unambiguous_fraction'],'net_lower':s['lower']['net'],'net_upper':s['upper']['net'],'WR_lower':s['lower']['WR'],'PF_lower':s['lower']['PF']}
                for f in [4,7.2]:
                    both=summary(rows,result,f)
                    for side in ['lower','upper']:
                        for k,v in both[side].items():scan[f'fee{f}_{side}_{k}']=v
                self.scans.append(scan)
            complete=[x for x in records if x[1]['known']==len(rows) and x[1]['unknown']==0]
            if not complete:return None
            # Only Net drives ranking. Coefficients resolve exact ties, not WR.
            return max(complete,key=lambda x:(x[1][mode]['net'],-x[0][0],-x[0][1]))
        initial=rank(self.coarse,'coarse')
        if initial is None:return None
        center=initial[0];local=sorted({(round(center[0]*i,8),round(center[1]*j,8)) for i in [.8,.9,1,1.1,1.2] for j in [.8,.9,1,1.1,1.2]})
        final=rank(sorted(set(local+[center])),'local')
        winner=max([initial,final],key=lambda x:x[1][mode]['net'])
        return {'config':winner[0],'coarse_config':center,'fee':fee,'scope':scope,'fit_n':len(rows),'objective':'SUM_NET_'+mode,'summary':winner[1],'local_grid':local}
def main():
    rows=load('inputs/trades65.json');rows.sort(key=lambda r:r['open_ms']);protocol=load('protocol.json');tape=Tape();paths={}
    for r in rows:paths[r['id']]=tape.path(r)
    print('Paths built',len(paths),flush=True);fit=Fit(rows,paths,protocol);boundary=ms('2026-12-09T13:46:25.073+00:00');dev=[];purged=[]
    for r in rows[:43]:
        x=paths[r['id']].outcome(5,5)
        if not x['unknown'] and x['latest_label_ms']<boundary:dev.append(r)
        else:purged.append(r['id'])
    hold=rows[43:];pairs=sorted(load('inputs/reference.json')['pairs']);global_fits={};pair_fits={};models={};comparisons={};current=fit.result(rows,(None,None))
    def add_model(name,result):
        models[name]=result;comparisons[name]={str(fee):{group:summary(rr,result,fee) for group,rr in [('all',rows),('development',dev),('holdout',hold)]} for fee in [4,7.2]}
    add_model('CURRENT_PUBLIC_FIRST_PASSAGE',current)
    for fee in [4,7.2]:
        tag='4' if fee==4 else '72';g=fit.fit(rows,fee,'global_full_'+tag);gd=fit.fit(dev,fee,'global_dev_'+tag);go=fit.fit(rows,fee,'global_optimistic_'+tag,mode='upper');gf=fit.fit(rows,fee,'global_flat_fee_'+tag,flat=True);global_fits[tag]={'full':g,'forward':gd,'optimistic':go,'flat_roundtrip_control':gf}
        add_model('GLOBAL_FULL_FEE'+tag,fit.result(rows,tuple(g['config'])));add_model('GLOBAL_FORWARD_FEE'+tag,fit.result(rows,tuple(gd['config'])));add_model('GLOBAL_OPTIMISTIC_FEE'+tag,fit.result(rows,tuple(go['config'])))
        residual=[r for r in rows if sum(v['symbol']==r['symbol'] for v in rows)<3]
        residual_dev=[r for r in dev if sum(v['symbol']==r['symbol'] for v in dev)<3]
        residual_fit=fit.fit(residual,fee,'residual_pool_full_'+tag)
        residual_forward=fit.fit(residual_dev,fee,'residual_pool_dev_'+tag) if residual_dev else gd
        global_fits[tag]['residual_pool_full']=residual_fit;global_fits[tag]['residual_pool_forward']=residual_forward
        full_hybrid={};forward_hybrid={};joint_hybrid={};joint_forward={};individual_only={};individual_current_fallback={};by_pair=[]
        for s in pairs:
            rr=[r for r in rows if r['symbol']==s];train=[r for r in dev if r['symbol']==s];test=[r for r in hold if r['symbol']==s]
            best=fit.fit(rr,fee,s+'_full_'+tag) if len(rr)>=3 else None;fw=fit.fit(train,fee,s+'_dev_'+tag) if len(train)>=3 else None
            cfg=tuple(best['config']) if best else tuple(g['config']);fcfg=tuple(fw['config']) if fw else tuple(gd['config']);fr=fit.result(rr,cfg);fwr=fit.result(rr,fcfg)
            full_hybrid.update(fr);forward_hybrid.update(fwr)
            joint_hybrid.update(fit.result(rr,tuple(best['config']) if best else tuple(residual_fit['config'])))
            joint_forward.update(fit.result(rr,tuple(fw['config']) if fw else tuple(residual_forward['config'])))
            if best:individual_only.update(fr);individual_current_fallback.update(fr)
            else:individual_current_fallback.update({r['id']:current[r['id']] for r in rr})
            by_pair.append({'symbol':s,'n':len(rr),'development_n':len(train),'holdout_n':len(test),'full_fit':best,'forward_fit':fw,'full_config_or_global_fallback':cfg,'forward_config_or_global_fallback':fcfg,'full_at_both_fees':{str(f):summary(rr,fr,f) for f in [4,7.2]},'forward_holdout_both_fees':{str(f):summary(test,fwr,f) for f in [4,7.2]},'current_both_fees':{str(f):summary(rr,current,f) for f in [4,7.2]},'status':'Недостаточно данных для индивидуального подбора' if len(rr)<3 else 'Предварительный максимум Net на той же выборке; потенциально переобучен'})
        pair_fits[tag]=by_pair;add_model('HYBRID_FULL_FEE'+tag,full_hybrid);add_model('HYBRID_FORWARD_FEE'+tag,forward_hybrid);add_model('INDIVIDUAL_CURRENT_FALLBACK_FEE'+tag,individual_current_fallback)
        add_model('HYBRID_JOINT_FULL_FEE'+tag,joint_hybrid);add_model('HYBRID_JOINT_FORWARD_FEE'+tag,joint_forward)
        eligible=[r for r in rows if sum(v['symbol']==r['symbol'] for v in rows)>=3]
        comparisons['INDIVIDUAL_ELIGIBLE_ONLY_FEE'+tag]={str(f):{'all':summary(eligible,individual_only,f),'n_excluded':len(rows)-len(eligible)} for f in [4,7.2]}
        print('Fee',fee,'global',g['config'],'hybrid',comparisons['HYBRID_FULL_FEE'+tag][str(fee)]['all']['lower']['net'],flush=True)
    # Actual executions repriced, not replaced by ideal public first passage.
    actual={str(f):{'net':sum(net(r,r['exit'],f) for r in rows),'flat_roundtrip_net':sum(net(r,r['exit'],f,flat=True) for r in rows),'recorded_net':sum(r['profit_usdt'] for r in rows)} for f in [4,7.2]}
    actual_errors=[{'id':r['id'],'error':abs(net(r,r['exit'],7.2)-r['profit_usdt'])} for r in rows if abs(net(r,r['exit'],7.2)-r['profit_usdt'])>2e-8]
    selected_summary={};selected_names=list(models)
    for name in selected_names:
        result=models[name];selected_summary[name]={'flat_roundtrip':{str(f):summary(rows,result,f,flat=True) for f in [4,7.2]},'first_print_fill':{str(f):summary(rows,result,f,printed=True) for f in [4,7.2]},'minus_1bp_per_side':{str(f):comparisons[name][str(f)]['all']['lower']['net']-sum(r['notional']*.0002 for r in rows if not result[r['id']]['unknown']) for f in [4,7.2]},'remove_best':{},'without_BTC':{},'one_OPEN_per_pair_gate':{}}
        for f in [4,7.2]:
            field='f4_lower' if f==4 else 'f72_lower';known=[r for r in rows if not result[r['id']]['unknown']];best_id=max(known,key=lambda r:result[r['id']][field])['id'];selected_summary[name]['remove_best'][str(f)]={'removed_id':best_id,'summary':summary([r for r in rows if r['id']!=best_id],result,f)};selected_summary[name]['without_BTC'][str(f)]=summary([r for r in rows if r['symbol']!='BTCUSDT'],result,f)
            accepted=[];blocked=[];until={}
            for r in rows:
                if until.get(r['symbol'],0)>r['open_ms']:blocked.append(r['id']);continue
                accepted.append(r);x=result[r['id']];until[r['symbol']]=x['latest_label_ms']
            selected_summary[name]['one_OPEN_per_pair_gate'][str(f)]={'accepted_n':len(accepted),'blocked_ids':blocked,'result':summary(accepted,result,f)}
    # Same coefficients, change only timestamp alignment. No re-optimization.
    aligned={r['id']:tape.path(r,start_ms=r.get('entry_exchange_ms',r['open_ms'])) for r in rows};alignment={}
    for name in ['CURRENT_PUBLIC_FIRST_PASSAGE','GLOBAL_FULL_FEE4','HYBRID_FULL_FEE4']:
        alt={}
        for r in rows:
            base=models[name][r['id']];a=(abs(base['tp_price']-r['fill'])/r['atr_price'],abs(base['sl_price']-r['fill'])/r['atr_price']);x=aligned[r['id']]
            # Reuse exact already-rounded price levels, avoid rounding a tick twice.
            orig=x.r;x.r={**r,'tp':base['tp_price'],'sl':base['sl_price']};alt[r['id']]=x.outcome(None,None);x.r=orig
        alignment[name]={str(f):summary(rows,alt,f) for f in [4,7.2]}
    scans=fit.scans;save('search_records.json.gz',scans);save('selected_outcomes.json.gz',models)
    save('results.json',{'cohort_n':len(rows),'cutoff':protocol['price_cutoff_utc'],'horizon_hours':48,'actual_repriced':actual,'actual_fee_validation_errors':actual_errors,'split':{'initial_development_n':43,'eligible_development_n':len(dev),'development_ids':[r['id'] for r in dev],'purged_ids':purged,'holdout_n':22,'boundary':'2026-12-09T13:46:25.073+00:00'},'coarse_cells':len(fit.coarse),'unique_evaluated_trade_configs':len(fit.cache),'global_fits':global_fits,'pair_fits':pair_fits,'comparisons':comparisons,'robustness':selected_summary,'exchange_timestamp_alignment_no_refit':alignment,'price_sources':{'available_daily_archives':len(tape.good),'source_first_print_by_model':{name:sum(v['print_fill_resolved'] for v in result.values()) for name,result in models.items()}}})
    with (OUT/'search_records.csv').open('w',encoding='utf-8-sig',newline='') as f:w=csv.DictWriter(f,fieldnames=scans[0]);w.writeheader();w.writerows(scans)
    # First passage of every evaluated barrier, even if the opposite barrier hit earlier.
    passages=[]
    for (ident,cfg),x in fit.cache.items():
        for side in ['TP','SL']:
            hit=x['first_'+side];p=hit['possible'];d=hit['definite'];passages.append({'id':ident,'tp_k':cfg[0],'sl_k':cfg[1],'barrier':side,'price':x[side.lower()+'_price'],'first_possible_utc':iso_us(p['lo']) if p else None,'first_definite_latest_utc':iso_us(d['hi']) if d else None,'source':p['source'] if p else None,'first_print_price':p['print_price'] if p else None,'unknown_outcome':x['unknown'],'ambiguous_order':x['ambiguous']})
    with (OUT/'first_passages.csv').open('w',encoding='utf-8-sig',newline='') as f:w=csv.DictWriter(f,fieldnames=passages[0]);w.writeheader();w.writerows(passages)
    print('Done',len(fit.cache),'trade-config calculations',flush=True)
if __name__=='__main__':main()

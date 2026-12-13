"""Independent per-pair axes, sum-Net objective, chronology-only validation."""
from pathlib import Path
import collections,csv,gzip,json,math
from engine import Tape,metrics,net
OUT=Path(__file__).resolve().parent
def read(name):return json.loads((OUT/name).read_text(encoding='utf-8'))
def save(name,value):
    raw=json.dumps(value,ensure_ascii=False,indent=2,allow_nan=False).encode()
    (OUT/name).write_bytes(gzip.compress(raw) if name.endswith('.gz') else raw)

class Fit:
    def __init__(self,rows,paths,protocol):self.rows=rows;self.paths=paths;self.p=protocol;self.cache={};self.scans=[]
    def result(self,rows,cfg):
        result={}
        for r in rows:
            key=(r['id'],tuple(cfg))
            if key not in self.cache:self.cache[key]=self.paths[r['id']].outcome(*cfg)
            result[r['id']]=self.cache[key]
        return result
    def fit(self,rows,scope,baseline=None):
        if len(rows)<3:return None
        axis=self.p['coefficients'];coarse={(a,b) for a in axis for b in axis}
        if baseline:coarse.add(tuple(baseline))
        def rank(configs,stage):
            results=[]
            for cfg in sorted(configs):
                m=metrics(rows,self.result(rows,cfg));scan={'scope':scope,'stage':stage,'k_tp':cfg[0],'k_sl':cfg[1],
                    'n':len(rows),'known':m['known'],'unknown':m['unknown'],'ambiguous':m['ambiguous'],
                    'net_lower':m['lower']['net'],'net_upper':m['upper']['net']}
                self.scans.append(scan)
                if m['known']==len(rows):results.append((cfg,m))
            return max(results,key=lambda x:(x[1]['lower']['net'],-x[0][0],-x[0][1])) if results else None
        initial=rank(coarse,'coarse')
        if initial is None:return None
        center=initial[0]
        local={(round(center[0]*i,8),round(center[1]*j,8)) for i in self.p['refinement_multipliers'] for j in self.p['refinement_multipliers']}
        final=rank(local,'local');winner=max([initial,final],key=lambda x:x[1]['lower']['net'])
        eligible_scans=[r for r in self.scans if r['scope']==scope and r['known']==len(rows)]
        optimistic=max(eligible_scans,key=lambda r:r['net_upper'])
        return {'config':winner[0],'coarse_config':center,'metrics':winner[1],'fit_n':len(rows),'objective':'SUM_NET_LOWER',
                'optimistic_envelope_config':[optimistic['k_tp'],optimistic['k_sl']],
                'optimistic_envelope_net':optimistic['net_upper'],'complete_grid_cells':len(eligible_scans),
                'edge_coarse':center[0] in (min(axis),max(axis)) or center[1] in (min(axis),max(axis)),
                'local_configs':sorted(local)}

def main():
    rows=read('inputs.json');protocol=read('protocol.json');config=read('current_configuration.json')['pairs'];tape=Tape()
    paths={r['id']:tape.path(r) for r in rows if r['atr_price'] is not None}
    retained=[r for r in rows if r['id'] in paths];fit=Fit(retained,paths,protocol)
    current={};full={};forward={};pairs=[];excluded=read('ATR_unavailable.json');purges=[]
    for symbol in sorted(config):
        rr=[r for r in retained if r['symbol']==symbol];cfg=tuple(map(float,config[symbol]))
        baseline=fit.result(rr,cfg);current.update(baseline);best=fit.fit(rr,symbol+'_full',baseline=cfg)
        bestcfg=tuple(best['config']) if best else cfg;best_result=fit.result(rr,bestcfg);full.update(best_result)
        split=max(1,int(len(rr)*.7));hold=rr[split:];boundary=hold[0]['open_ms']*1000 if hold else None
        train=[r for r in rr[:split] if boundary is not None and paths[r['id']].start+48*3600000000<=boundary]
        purge=[r['id'] for r in rr[:split] if r not in train];purges.extend(purge)
        fw=fit.fit(train,symbol+'_train') if len(train)>=3 and len(hold)>=3 else None
        forwardcfg=tuple(fw['config']) if fw else cfg
        fr=fit.result(rr,forwardcfg);forward.update(fr)
        # Sensitivity to local coefficient perturbation, never used for selecting
        # the already frozen train winner after looking at holdout.
        neighbors=[]
        for a,b in [(bestcfg[0]*x,bestcfg[1]*y) for x,y in [(.9,1),(1.1,1),(1,.9),(1,1.1),(.9,.9),(1.1,1.1)]]:
            c=(round(a,8),round(b,8));m=metrics(rr,fit.result(rr,c));neighbors.append({'config':c,'metrics':m})
        item={'symbol':symbol,'selected_n':sum(r['symbol']==symbol for r in rows),'replay_input_n':len(rr),
            'ATR_saved_n':sum(r['atr_source']=='saved_scenario_frozen' for r in rr),'ATR_reconstructed_entry_n':sum(r['atr_source']!='saved_scenario_frozen' for r in rr),
            'current_config':cfg,'current':metrics(rr,baseline),'full_fit':best,'optimized_config':bestcfg,'optimized':metrics(rr,best_result),
            'training_n':len(train),'purged_ids':purge,'holdout_n':len(hold),'holdout_boundary_us':boundary,'train_fit':fw,
            'forward_config':forwardcfg,'forward_individually_fitted':fw is not None,
            'holdout_current':metrics(hold,baseline),'holdout_forward':metrics(hold,fr),'holdout_full_fit_in_sample':metrics(hold,best_result),
            'neighbors_no_refit':neighbors,'small_sample_warning':len(rr)<30 or len(train)<10 or len(hold)<5,
            'max_planned_SL_loss_USDT':max((r['notional']*bestcfg[1]*r['atr_price']/r['fill'] for r in rr),default=None)}
        if rr:
            winner=max(rr,key=lambda r:best_result[r['id']]['lower'] if best_result[r['id']].get('lower') is not None else -float('inf'))
            item['remove_best_trade']={'removed_id':winner['id'],'metrics':metrics([r for r in rr if r['id']!=winner['id']],best_result)}
        pairs.append(item);print(symbol,len(rr),'current',item['current']['lower']['net'],'best',bestcfg,item['optimized']['lower']['net'],'hold',len(hold),flush=True)
    # Same coefficients, scenario-time ATR instead of Entry proxy where available.
    scenario_result={};scenario_missing=[]
    for r in retained:
        item=next(p for p in pairs if p['symbol']==r['symbol'])
        if r['atr_source']=='saved_scenario_frozen':scenario_result[r['id']]=full[r['id']];continue
        if r['scenario_atr_price'] is None:scenario_missing.append(r['id']);continue
        changed={**r,'atr_price':r['scenario_atr_price']};scenario_result[r['id']]=tape.path(changed).outcome(*item['optimized_config'])
    actual_errors=[{'id':r['id'],'error':net(r,r['actual_exit'])-r['actual_net']} for r in rows if abs(net(r,r['actual_exit'])-r['actual_net'])>2e-7]
    summary={'cohort_n':len(rows),'replay_input_n':len(retained),'excluded_ATR':excluded,'price_cutoff':protocol['price_cutoff_utc'],
        'portfolio_current':metrics(retained,current),'portfolio_full_fit':metrics(retained,full),'portfolio_forward_all_entries':metrics(retained,forward),
        'holdout_current':metrics([r for r in retained if r['open_ms']*1000>=next(p for p in pairs if p['symbol']==r['symbol'])['holdout_boundary_us']],current),
        'holdout_forward':metrics([r for r in retained if r['open_ms']*1000>=next(p for p in pairs if p['symbol']==r['symbol'])['holdout_boundary_us']],forward),
        'scenario_ATR_sensitivity_no_refit':metrics([r for r in retained if r['id'] in scenario_result],scenario_result),
        'scenario_ATR_missing':scenario_missing,'actual_accounting_errors':actual_errors,
        'actual_recorded_net':sum(r['actual_net'] for r in rows),'unique_trade_configs':len(fit.cache),'search_rows':len(fit.scans),
        'all_purged_ids':purges,'paths_all_tick':sum(p.minute_segments==0 for p in paths.values()),
        'paths_mixed':sum(p.minute_segments>0 for p in paths.values()),'roundtrip_fee_bps':7.2}
    validated=[r for r in retained if next(p for p in pairs if p['symbol']==r['symbol'])['forward_individually_fitted']
               and r['open_ms']*1000>=next(p for p in pairs if p['symbol']==r['symbol'])['holdout_boundary_us']]
    summary['trained_pairs_holdout_current']=metrics(validated,current)
    summary['trained_pairs_holdout_forward']=metrics(validated,forward)
    summary['one_bp_each_side_flat_cost_sensitivity']={'extra_total_cost':sum(r['notional']*.0002 for r in retained),
        'current_lower_after_cost':summary['portfolio_current']['lower']['net']-sum(r['notional']*.0002 for r in retained),
        'optimized_lower_after_cost':summary['portfolio_full_fit']['lower']['net']-sum(r['notional']*.0002 for r in retained)}
    save('results.json',{'summary':summary,'pairs':pairs});save('selected_outcomes.json.gz',{'current':current,'optimized':full,'forward':forward,'scenario_ATR_sensitivity':scenario_result})
    save('search_records.json.gz',fit.scans)
    with (OUT/'search_records.csv').open('w',encoding='utf-8-sig',newline='') as f:w=csv.DictWriter(f,fieldnames=list(fit.scans[0]));w.writeheader();w.writerows(fit.scans)
    print('PORTFOLIO',summary['portfolio_current']['lower']['net'],summary['portfolio_full_fit']['lower']['net'],flush=True)
if __name__=='__main__':main()

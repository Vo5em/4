"""Additional counterfactual ATR sensitivity, no coefficient fitting."""
from analyze import *
def main():
    rows=read('inputs.json');groups=read('period_boundaries.json');qid={i:g['period'] for g in groups for i in g['ids']};models=json.loads((OUT/'models.json').read_text());base={int(i):v for i,v in json.loads(gzip.decompress((OUT/'selected_outcomes.json.gz').read_bytes()))['baseline'].items()};rr=[r for r in rows if r['id'] in base]
    sources=[]
    for q in range(1,5):
        for source in ['saved_scenario_frozen','reconstructed_at_Entry_499_closed']:
            sub=[r for r in rr if qid[r['id']]==q and r['atr_source']==source];sources.append({'quarter':q,'source':source,**summary(sub,base)})
    csvout('baseline_ATR_source_groups.csv',sources)
    context=[]
    for q in range(1,5):
        sub=[r for r in rr if qid[r['id']]==q];context.append({'quarter':q,'N':len(sub),'saved_n':sum(r['atr_source']=='saved_scenario_frozen' for r in sub),'short_n':sum(r['side']=='short' for r in sub),'Entry_days':len({r['opened_at'][:10] for r in sub}),'median_P1_Entry_seconds':float(np.median([r['p1_to_entry_seconds'] for r in sub]))})
    csvout('baseline_context.csv',context)
    print('Loading cached paths for conservative window diagnostics and no-refit ATR sensitivity',flush=True)
    tape=a.Tape();paths={r['id']:tape.path(r) for r in rr};race=[]
    for r in rr:
        cut=a.open_us(r)+30*60000000;path=paths[r['id']]
        for k in [.5,1,2]:
            sign=1 if r['side']=='long' else -1;f=path.first(r['fill']+sign*k*r['atr_price'],True);b=path.first(r['fill']-sign*k*r['atr_price'],False)
            fa=f['definite']['hi'] if f['definite'] else float('inf');ba=b['definite']['hi'] if b['definite'] else float('inf');fp=f['possible']['lo'] if f['possible'] else float('inf');bp=b['possible']['lo'] if b['possible'] else float('inf')
            race.append({'id':r['id'],'symbol':r['symbol'],'quarter':qid[r['id']],'k':k,'full30_coverage':path.end>=cut,'favorable_by30':fa<=cut,'adverse_by30':ba<=cut,'favorable_first_by30':fa<bp and fa<=cut,'adverse_first_by30':ba<fp and ba<=cut,'equal_or_neither':not ((fa<bp and fa<=cut)or(ba<fp and ba<=cut))})
    csvout('fixed_ATR_races.csv',race)
    sens=[];details={}
    for name,model in models.items():
        selected={c['symbol']:c for c in model['selected']};values={};facts=[];missing=[]
        for r in rr:
            replacement=r['atr_price'] if r['atr_source']=='saved_scenario_frozen' else r.get('scenario_atr_price')
            if replacement is None:missing.append(r['id']);continue
            changed={**r,'atr_price':replacement};cfg=selected[r['symbol']];g=a.cap_prices(changed,cfg['k_tp'],cfg['k_sl'],150,'dynamic');v=a.outcome_at_prices(paths[r['id']],g['TP'],g['SL']);values[r['id']]=v
            facts.append({'id':r['id'],'quarter':qid[r['id']],'source':r['atr_source'],'relative_ATR_change':replacement/r['atr_price']-1,'risk_gt30':-a.net(r,g['SL'])>30+1e-8,'tp_not_covers_fees':a.net(r,g['TP'])<=1e-10,'cap_invalid':not g['cap_ok'],'unknown':v['unknown']})
        for q in [0,1,2,3,4]:
            sub=[r for r in rr if q==0 or qid[r['id']]==q];known=[r for r in sub if r['id'] in values and not values[r['id']]['unknown']];ff=[f for f in facts if q==0 or f['quarter']==q];m=summary(known,values)
            sens.append({'model':name,'quarter':'ALL' if q==0 else str(q),'original_N':len(sub),'known_N':len(known),'unknown_or_missing':len(sub)-len(known),'Net_known':m['Net'],'full_Net':m['Net'] if len(sub)==len(known) else None,'risk_gt30':sum(f['risk_gt30'] for f in ff),'TP_fee_fail':sum(f['tp_not_covers_fees'] for f in ff),'cap_invalid':sum(f['cap_invalid'] for f in ff)})
        details[name]={'missing_ids':missing,'facts':facts,'outcomes':values};print('No-refit scenario ATR',name,sens[-5],flush=True)
    csvout('scenario_ATR_sensitivity.csv',sens);save('scenario_ATR_sensitivity.json.gz',details)
if __name__=='__main__':main()

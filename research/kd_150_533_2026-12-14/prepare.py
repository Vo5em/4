from adapter import *
def iso(us):return datetime.fromtimestamp(us/1e6,timezone.utc).isoformat()
def main():
    OUT.mkdir(exist_ok=True);(OUT/'inputs.json').write_bytes((PREVIOUS/'inputs.json').read_bytes());rows=load('inputs.json');old=read(PREVIOUS/'results.json')
    previous_out=json.loads(gzip.decompress((PREVIOUS/'selected_outcomes.json.gz').read_bytes()))['dynamic_150']
    baseline={p['symbol']:next(v['selection'] for v in p['variants'] if v['model']=='dynamic' and v['cap_bps']==150) for p in old['pairs']}
    save('A_frozen_parameters.json',{s:{'k_tp':v['config'][0],'k_sl':v['config'][1]} for s,v in baseline.items()});save('A_frozen_outcomes.json.gz',previous_out)
    assert abs(old['summary']['dynamic_150']['lower']['net']-865.9388418277928)<1e-8
    rr=sorted(rows,key=lambda r:(open_us(r),r['id']));cuts=[open_us(rr[int(len(rr)*i/4)]) for i in [1,2,3]]
    coverage=read(PREVIOUS/'price_coverage.json');bounds=[open_us(rr[0]),*cuts,max(x['cut_us'] for x in coverage.values())+1]
    groups=[]
    for i,(lo,hi) in enumerate(zip(bounds,bounds[1:]),1):
        subset=[r for r in rr if lo<=open_us(r)<hi];groups.append({'period':i,'start_us':lo,'end_exclusive_us':hi,'start_UTC':iso(lo),'end_exclusive_UTC':iso(hi),'n_original':len(subset),'ids':[r['id'] for r in subset]})
    assert sum(x['n_original'] for x in groups)==533
    save('period_boundaries.json',groups)
    oldprotocol=read(PREVIOUS/'protocol.json');protocol={'cohort_n':533,'inputs_sha256':sha(OUT/'inputs.json'),'baseline_A_parameters_sha256':sha(OUT/'A_frozen_parameters.json'),'baseline_A_outcomes_sha256':sha(OUT/'A_frozen_outcomes.json.gz'),'source_prior_results_sha256':sha(PREVIOUS/'results.json'),
        'TP_cap_bps':150,'TP_model':'dynamic min(kTP*frozenATR,Entry*150/10000), cap inner tick correction; same as previous study',
        'objective':'Max conservative SUM Net, after ALL per-pair constraints. Top3 removal is diagnostic, NOT an additional hard eligibility condition.',
        'required':'All Entry outcomes resolved, wins>losses, WR>0.5, Net>0, all planned SL net losses<=30, every rounded TP Net>0, every rounded TP<=150bps. Worst chronology envelope used.',
        'search':'Previous full dynamic150 assessed pool plus independent fine axes and cap/ATR anchors, local25-cell refinements around top eligible, top Net and top win-count centers. If no eligible: additional dense geometric/linear TP/SL mesh. Finite explored maximum, not continuous impossibility proof.',
        'TP_axis':[.01,.02,.05,.075,.1,.125,.15,.175,.2,.225,.25,.275,.3,.35,.4,.45,.5,.6,.7,.75,.8,.9,1,1.1,1.25,1.5,1.75,2,2.5,3,4,6,8,12,16,24],
        'SL_axis':[.005,.01,.02,.025,.05,.075,.1,.125,.15,.175,.2,.225,.25,.275,.3,.35,.4,.45,.5,.6,.7,.75,.8,.9,1,1.1,1.25,1.5,1.75,2,2.25,2.5,2.75,3,3.5,4,5,6,8,12,16,24],
        'refinement_multipliers':[.8,.9,1,1.1,1.2],'no_TIME30':True,'no_TIME45':True,'no_fixed_holding_limit':True,'fees':'750notional,30margin,25x,entry Maker3.6bps +exit Maker3.6bps on exit notional',
        'quarters':'Common Entry time quantiles of all533, equal timestamps never split. Last boundary extends to data cutoff so realized late exits also have a calendar period. Coefficients fit all533 first, frozen before quarter analysis. NOT out-of-sample.',
        'no_candidate':'Explicit NO_ADMISSIBLE_CONFIG, no fallback and no zero PnL. New-model financial subtotal only qualified pairs; old A separately on all533 and exact matched new subset.',
        'baseline_note':'Old A is previous trim3-selected150bps865.94, not reoptimized. New B uses max Net and finer search; changes cannot be attributed solely to K/D constraint.',
        'production_files_before':{n:sha(ROOT/n) for n in oldprotocol['production_files_before']},'research_only':True,'apply_automatically':False}
    save('protocol.json',protocol);print('Frozen old A865.94; quarter Entry counts:',[x['n_original'] for x in groups])
if __name__=='__main__':main()

"""Frozen-entry quality analysis. Production untouched; no outcome-based new tuning."""
from collections import Counter,defaultdict
from datetime import timedelta
import csv,hashlib,subprocess,gzip
from scipy.optimize import minimize
from scipy.special import expit
from scipy.stats import spearmanr,mannwhitneyu
from core import *
from trade_features import enrich
sys.path.insert(0,str(ROOT))
from script.level_phase import analyze_level_phase,classify_level_trading_status

OLDRESET='2026-11-25T21:52:21.487589+00:00'
START='2026-12-05T15:01:46+00:00'
FEATURES=['decision_reclaim_ATR','countertrend_return30_ATR','log_wall_ratio','wall_level_ATR','p1_age_fraction']


def export(name,rows):
    keys=list(dict.fromkeys(k for r in rows for k,v in r.items() if not isinstance(v,(dict,list))))
    with (OUT/name).open('w',encoding='utf-8-sig',newline='') as f:
        w=csv.DictWriter(f,fieldnames=keys,extrasaction='ignore');w.writeheader();w.writerows(rows)


def selected_metrics(rows,hours=None):
    rr=sorted(rows,key=lambda r:r.get('close_ms') or 0);m=metrics(rr)
    m['kd']=m['wins']/m['losses'] if m['losses'] else None
    m['entry_days']=len({iso(r['entry_ms'])[:10] for r in rr}) if rr else 0
    m['trades_per_hour']=len(rr)/hours if hours else None
    m['net_slip1']=sum(r['net_usdt']-r['notional_usdt']*(1+r['exit_fill']/r['entry_fill'])*.0001 for r in rr)
    m['net_slip3']=sum(r['net_usdt']-r['notional_usdt']*(1+r['exit_fill']/r['entry_fill'])*.0003 for r in rr)
    m['joint_day_CI']=block_ci(rr)
    return m


def features_at_decision(row,f):
    stamp=row['entry_ms'] or row['pending_ms'];j=before(f,stamp);side=1 if row['side']=='long' else -1
    row['decision_last_closed_ms']=int(f.end_ms.iloc[j]);unit=float(f.ATR14.iloc[j]);row['decision_ATR14']=unit
    for n in [1,3,6,12,48]:row[f'decision_return{n}_bps']=float(f[f'return{n}_bps'].iloc[j])
    row.update(decision_ADX14=float(f.ADX14.iloc[j]),decision_ER48=float(f.ER48.iloc[j]),decision_regime=str(f.regime.iloc[j]),
               relative_volatility=float(f.ATR14.iloc[j]/f.ATR42.iloc[j]),countertrend_return30_ATR=-side*float(f.return6_bps.iloc[j])/unit,
               log_wall_ratio=float(np.log(max(row['wall_ratio'],1e-8))),p1_age_fraction=row['p1_to_entry_minutes']/10 if row['p1_to_entry_minutes'] is not None else None)
    row['decision_reclaim_bps']=side*(row['entry_fill']-row['level_price'])/row['level_price']*10000 if row['level_price'] else None
    row['decision_reclaim_ATR']=row['decision_reclaim_bps']/unit if row['decision_reclaim_bps'] is not None else None
    row['planned_reclaim_bps']=side*(row['entry_plan']-row['level_price'])/row['level_price']*10000 if row['level_price'] else None
    row['scenario_to_p1_seconds']=(row['point1_ms']-row['scenario_ms'])/1000 if row['point1_ms'] is not None and row['scenario_ms'] is not None else None
    row['p2_to_entry_seconds']=(row['entry_ms']-row['point2_ms'])/1000 if row['entry_ms'] is not None and row['point2_ms'] is not None else None
    row['p1_to_entry_seconds_exact']=None
    return row


def raw_to_features(raw,frames):
    r=features_at_decision(enrich(raw,frames),frames[raw['symbol']]);meta=decode(raw.get('strategy_metadata')) or {};sc=meta.get('scenario') or {}
    if raw.get('opened_at') and sc.get('point_1_reached_at'):
        r['p1_to_entry_seconds_exact']=(dt(raw['opened_at'])-dt(sc['point_1_reached_at'])).total_seconds()
    r['saved_p1_limit_seconds']=sc.get('p1_to_entry_timeout_seconds');r['saved_p1_deadline']=sc.get('p1_to_entry_deadline_at')
    r['wall_lifecycle_ended_before_pending']=sc.get('wall_lifecycle_ended',False) if 'p1_to_entry_timeout_seconds' in sc else None
    r['wall_level_ATR']=r['wall_level_bps']/r['decision_ATR14'] if r['wall_level_bps'] is not None else None
    # Full closed 1m only: never let the entry minute's later high/low predict entry.
    a=np.array(candles(raw['symbol'],1));start=r['point1_ms'];end=r['entry_ms']
    if start and end and r['level_price']:
        pre=a[(a[:,0]>=start)&(a[:,0]+60000<=end)];side=1 if r['side']=='long' else -1;L=r['level_price']
        r['penetration_preentry_closed1m_bps']=float(max(0,(L-pre[:,3].min())/L*10000 if side==1 else (pre[:,2].max()-L)/L*10000)) if len(pre) else None
        r['penetration_preentry_closed1m_n']=len(pre)
    return r


def phase_entry(r,f):
    if not r['level_price']:return {'id':r['id'],'available':False}
    j=before(f,r['entry_ms']);bars=[{'low':x.low,'high':x.high,'close':x.close,'start_time':datetime.fromtimestamp(x.ms/1000,timezone.utc)} for x in f.iloc[max(0,j-498):j+1].itertuples()]
    phase=analyze_level_phase(r['level_price'],bars)
    gate=classify_level_trading_status({'price':r['level_price'],'type':r['level_type'],**phase},r['entry_fill'],r['tick_size'],price_fresh=True,snapshot_fresh=True)
    side=1 if r['side']=='long' else -1;last=f.close.iloc[max(0,j-2):j+1].to_numpy()
    return {'id':r['id'],'available':True,'formal_broken':gate['trading_status']=='BROKEN','hypothetical_level_status_at_entry':gate['trading_status'],
            'prior3_beyond20':bool(len(last)==3 and np.all(side*(last-r['level_price'])/r['level_price']*10000<=-20)),
            'decision_reclaimed':r['decision_reclaim_bps']>=0,'phase_last_closed_ms':int(f.end_ms.iloc[j])}


def lifecycle(snap):
    rows=[];bad=[];captures=[]
    for r in snap['virtual_trades']:
        meta=decode(r.get('strategy_metadata')) or {};sc=meta.get('scenario') or {};z={'id':r['id'],'symbol':r['symbol'],'status':r['status'],'p1':sc.get('point_1_reached_at'),'deadline':sc.get('p1_to_entry_deadline_at'),'limit':sc.get('p1_to_entry_timeout_seconds'),'close_reason':r['close_reason']}
        times={'scenario':sc.get('created_at'),'p1':sc.get('point_1_reached_at'),'p2':sc.get('point_2_reached_at'),'pending':r['created_at'],'entry':r['opened_at']}
        for label,a,b in [('scenario_p1','scenario','p1'),('p1_p2','p1','p2'),('p2_pending','p2','pending'),('pending_entry','pending','entry'),('p1_entry','p1','entry')]:
            z[label+'_seconds']=(dt(times[b])-dt(times[a])).total_seconds() if times[a] and times[b] else None
        if z['p1_entry_seconds'] is not None and not 0<=z['p1_entry_seconds']<600:bad.append(r['id'])
        z['deadline_math_correct']=bool(z['p1'] and z['deadline'] and abs((dt(z['deadline'])-dt(z['p1'])).total_seconds()-float(z['limit']))<1e-6)
        if r['opened_at'] and not z['deadline_math_correct']:bad.append(r['id'])
        rows.append(z)
        captures.append(sc)
    journals=[]
    for p in (OUT/'journals').glob('*.gz'):
        for line in gzip.decompress(p.read_bytes()).decode().splitlines():
            try:row=json.loads(line)
            except ValueError:continue
            if ms(row.get('at'))<=ms(snap['identity']['snapshot_at']):journals.append(row)
    visible={};source_counts=defaultdict(set);state_counts={};counters={};scenarios=[]
    for raw in snap['pair_strategy_configs']:
        states=decode(raw['strategy_state']) or {};fb=states.get('false_breakout',{});counters[raw['symbol']]=fb.get('counters',{})
        for wall_id,sc in fb.get('scenarios',{}).items():
            scenarios.append({'symbol':raw['symbol'],**sc})
            if sc.get('cancel_reason')=='P1_TO_ENTRY_TIMEOUT' or sc.get('terminal_reason')=='P1_TO_ENTRY_TIMEOUT':
                key=(raw['symbol'],wall_id);visible[key]=sc;source_counts['strategy_state'].add(key)
    for row in journals:
        if row.get('cancel_reason')=='P1_TO_ENTRY_TIMEOUT' or row.get('terminal_reason')=='P1_TO_ENTRY_TIMEOUT':
            key=(row['symbol'],row.get('wall_id'));visible[key]=row;source_counts['retained_journal'].add(key)
    for r in snap['virtual_trades']:
        if r['close_reason']=='P1_TO_ENTRY_TIMEOUT':
            key=(r['symbol'],r['wall_id']);visible[key]=r;source_counts['current_cancelled_rows'].add(key)
    reasons=Counter(r['close_reason'] for r in snap['virtual_trades'] if r['status']=='cancelled')
    hist=Counter(sc.get('cancel_reason') or sc.get('terminal_reason') for sc in scenarios if sc.get('status')=='CANCELLED')
    result={'trades':rows,'opened_age_violation_ids':sorted(set(bad)),'cancelled_rows_reasons':dict(reasons),
            'state_terminal_reasons':dict(hist),'timeout_unique_visible_lower_bound':len(visible),'timeout_counts_by_source':{k:len(v) for k,v in source_counts.items()},
            'timeout_visible_by_pair':dict(Counter(k[0] for k in visible)),'state_counters_by_pair':counters,
            'state_scenarios':scenarios,'journal_first_utc':min((x['at'] for x in journals),default=None),'journal_last_utc':max((x['at'] for x in journals),default=None),
            'journal_events':dict(Counter(x['event'] for x in journals)),'warning':'Visible timeout count is a lower bound, not all cancellations. Rotating logs/cleanup intentional. Prevented win/loss outcomes not identifiable without full signal/L2 history.'}
    save('lifecycle.json',result);export('lifecycle.csv',rows);return result


def fit_score(train,lam):
    X=np.array([[r.get(k,np.nan) if r.get(k) is not None else np.nan for k in FEATURES] for r in train]);med=np.nanmedian(X,axis=0);X=np.where(np.isfinite(X),X,med);scale=np.quantile(X,.75,axis=0)-np.quantile(X,.25,axis=0);scale=np.where(scale>1e-8,scale,1.)
    Z=np.c_[np.ones(len(X)),np.clip((X-med)/scale,-3,3)];y=np.array([r['net_usdt']>0 for r in train],float)
    def fun(b):return float(np.sum(np.logaddexp(0,Z@b)-y*(Z@b))+.5*lam*np.dot(b[1:],b[1:]))
    def jac(b):return Z.T@(expit(Z@b)-y)+np.r_[0,lam*b[1:]]
    fit=minimize(fun,np.zeros(Z.shape[1]),jac=jac,method='BFGS',options={'gtol':1e-7})
    return {'features':FEATURES,'lambda':lam,'median':med,'scale_IQR':scale,'coefficients':fit.x,'success':bool(fit.success or np.linalg.norm(jac(fit.x))<1e-5),'gradient_norm':float(np.linalg.norm(jac(fit.x)))}


def predict(model,r):
    x=np.array([r.get(k) if r.get(k) is not None else np.nan for k in FEATURES],float);x=np.where(np.isfinite(x),x,model['median']);z=np.r_[1,np.clip((x-model['median'])/model['scale_IQR'],-3,3)];p=float(expit(z@model['coefficients']))
    side=1 if r['side']=='long' else -1;N=r['notional_usdt'];e=r['entry_fill'];fee=r['entry_fee_usdt'];rate=r['fee_rate']
    def net(price):return N*side*(price/e-1)-fee-N*price/e*rate
    return p,p*net(r['tp_price'])+(1-p)*net(r['sl_price'])


def filters(old,new):
    old=[r for r in old if r['p1_to_entry_seconds_exact'] is not None and 0<=r['p1_to_entry_seconds_exact']<600 and r['level_price']]
    cut=int(ms(OLDRESET)+.7*(ms(RESET)-ms(OLDRESET)));train=[r for r in old if r['entry_ms']+21600000<=cut and r['close_ms']<=cut];validation=[r for r in old if r['entry_ms']>=cut]
    if len(train)<30:raise ValueError('Insufficient old training observations')
    quantiles={q:float(np.quantile([r['countertrend_return30_ATR'] for r in train],q)) for q in [.85,.90,.95]}
    wq=float(np.quantile([r['wall_level_ATR'] for r in train],.75));models={lam:fit_score(train,lam) for lam in [5,10,20]}
    for r in old+new:
        for lam,model in models.items():r[f'score_probability_{lam}'],r[f'score_expected_net_{lam}']=predict(model,r)
    rules=[('baseline',lambda r:True),('A_primary_distance8_AND_reclaim',lambda r:r['wall_level_bps']<=8 and r['decision_reclaim_bps']>=0),
           ('A1_distance8',lambda r:r['wall_level_bps']<=8),('A1_distance7',lambda r:r['wall_level_bps']<=7),('A1_distance9',lambda r:r['wall_level_bps']<=9),
           ('A2_trigger_reclaimed',lambda r:r['decision_reclaim_bps']>=0),('A2_plannedP1_reclaimed',lambda r:r['planned_reclaim_bps']>=0),
           ('A3_no_prior3_beyond20',lambda r:not r['prior3_beyond20']),
           ('B_primary_adverse_impulse_q90',lambda r:r['countertrend_return30_ATR']<=quantiles[.9]),
           ('B_sensitivity_q85',lambda r:r['countertrend_return30_ATR']<=quantiles[.85]),('B_sensitivity_q95',lambda r:r['countertrend_return30_ATR']<=quantiles[.95]),
           ('B_control_wall_ATR_q75',lambda r:r['wall_level_ATR']<=wq),
           ('C_primary_ridge10_expected_net_positive',lambda r:r['score_expected_net_10']>0),
           ('C_sensitivity_ridge5',lambda r:r['score_expected_net_5']>0),('C_sensitivity_ridge20',lambda r:r['score_expected_net_20']>0)]
    output=[];decisions=[]
    for period,rows in [('old_fit',train),('old_reused_later',validation),('new_diagnostic',new),('new_first46',sorted(new,key=lambda r:r['close_ms'])[:46])]:
        hours=(max(r['entry_ms'] for r in rows)-min(r['entry_ms'] for r in rows))/3600000 if len(rows)>1 else None
        for name,fn in rules:
            accepted=[r for r in rows if fn(r)];rejected=[r for r in rows if not fn(r)];baseline=selected_metrics(rows)
            output.append({'period':period,'rule':name,'population_n':len(rows),'accepted':selected_metrics(accepted,hours),'excluded':selected_metrics(rejected,hours),
                           'retained_fraction':len(accepted)/len(rows) if rows else None,'net_delta_from_exclusion':-sum(r['net_usdt'] for r in rejected),
                           'paired_day_delta_CI':block_ci([{**r,'net_usdt':0 if fn(r) else -r['net_usdt']} for r in rows])})
            for r in rows:decisions.append({'period':period,'rule':name,'id':r['id'],'accept':bool(fn(r)),'actual_net':r['net_usdt']})
    result={'split_utc':iso(cut),'purge_hours':6,'fit_n':len(train),'reused_old_validation_n':len(validation),
            'thresholds':{'impulse_training_quantiles':quantiles,'wall_level_ATR_training_q75':wq},'models':models,'rows':output,
            'comparisons_n':len(rules),'warning':'All tests are conditional selection on recorded original fills. No full alternative strategy replay; new selected bad period not a pristine holdout. No TP/SL tuning; all declared variants shown.'}
    save('filter_results.json',result);save('filter_decisions.json.gz',decisions);export('filter_comparison.csv',[{'period':r['period'],'rule':r['rule'],'n_kept':r['accepted']['n'],'net_kept':r['accepted']['net_usdt'],'expectancy_kept':r['accepted']['mean_net_usdt'],'win_rate_kept':r['accepted']['win_rate'],'PF_kept':r['accepted']['profit_factor'],'DD_kept':r['accepted']['closed_history_max_dd_usdt'],'n_excluded':r['excluded']['n'],'wins_excluded':r['excluded']['wins'],'losses_excluded':r['excluded']['losses'],'net_excluded':r['excluded']['net_usdt'],'net_delta':r['net_delta_from_exclusion'],'net_slip3':r['accepted']['net_slip3']} for r in output])
    return result


def main():
    snap=snapshot();frames={s:frame(s) for s in PAIRS};print('frames ready',flush=True)
    original=json.loads((ROOT/'research/audit7d_2026-12-03/database_snapshot_20261203T113502Z.json').read_text())
    backup=json.loads((ROOT/'research/reset_2026-12-05/backup_manifest.json').read_text())['snapshot']
    rawold=backup['data']['virtual_trades'];old=[raw_to_features(r,frames) for r in rawold if r['status']=='closed']
    print('old features',len(old),flush=True)
    current=[raw_to_features(r,frames) for r in snap['virtual_trades']];new=sorted([r for r in current if r['status']=='closed'],key=lambda r:r['close_ms'])
    print('new features',len(new),flush=True)
    phase={r['id']:phase_entry(r,frames[r['symbol']]) for r in old+new}
    print('phases ready',flush=True)
    for r in old+new:r.update({k:v for k,v in phase[r['id']].items() if k not in ['id','available']})
    save('phase_comparison.json',list(phase.values()));save('trades_enriched.json',{'closed':new,'all_current':current});save('old_enriched.json',old)
    life=lifecycle(snap);fil=filters(old,new)
    save('trades_enriched.json',{'closed':new,'all_current':current});save('old_enriched.json',old)
    provenance={'new_snapshot':snap['identity'],'last_reset_transaction_timestamp':RESET,'reset_readback_at':json.loads((ROOT/'research/reset_2026-12-05/execution_receipt.json').read_text())['after']['identity']['at_utc'],
                'first_new_entry':min(r['opened_at'] for r in new),'last_new_close':new[-1]['closed_at'],'service':snap['service'],'git_head':snap['git_head'],
                'code_matches_local':not snap['semantic_source_differences'],'source_mtime':snap['source_stat'],'old_saved_600_metadata_rows':sum(bool((decode(r.get('strategy_metadata')) or {}).get('scenario',{}).get('p1_to_entry_timeout_seconds')) for r in rawold),
                'business_source_changes_from_dec3':[p for p,h in snap['vps_source_sha256'].items() if original['vps_source_sha256'].get(p)!=h],
                'code_timer_env_file':snap['p1_limit_env_file'],'code_timer_process_env':snap['p1_limit_process_environment'],
                'deployment_time_status':'Commit14:12:01 UTC and file mtimes14:14:47 UTC are evidence, not deployment command timestamp. Known process starts15:01:46 after reset. Every previous backup row lacks saved timer; cohort split is not a same-market randomized comparison.'}
    differences=[]
    def canonical(r):
        return {k:str(v) for k,v in r.items() if k not in {'updated_at','strategy_state'} and v is not None}
    for a in original['trading_pairs']:
        b=next(r for r in snap['trading_pairs'] if r['symbol']==a['symbol'])
        for k,v in canonical(a).items():
            try:same=float(v)==float(canonical(b).get(k,'nan'))
            except (ValueError,TypeError):same=v==canonical(b).get(k)
            if not same:differences.append({'symbol':a['symbol'],'field':k,'old':a[k],'new':b.get(k)})
    provenance['pair_setting_changes']=differences;save('provenance.json',provenance)
    groups=[]
    for period,rows in [('old_all612',old),('old_original323',[r for r in old if r['id'] in {x['id'] for x in original['virtual_trades'] if x['status']=='closed'}]),('old_fast',[r for r in old if r['p1_to_entry_seconds_exact'] is not None and r['p1_to_entry_seconds_exact']<600]),('new54',new),('new_first46',new[:46])]:
        groups.append({'period':period,**selected_metrics(rows)})
    pairs=[{'symbol':s,'old':selected_metrics([r for r in old if r['symbol']==s]),'old_fast':selected_metrics([r for r in old if r['symbol']==s and r['p1_to_entry_seconds_exact'] is not None and r['p1_to_entry_seconds_exact']<600]),'new':selected_metrics([r for r in new if r['symbol']==s])} for s in PAIRS]
    slices=[]
    for label,field,edges in [('p1_entry','p1_to_entry_seconds_exact',[0,60,180,300,450,600]),('p1_p2','p1_to_p2_minutes',[0,1,3,5,10]),('p2_entry','p2_to_entry_seconds',[0,30,60,180,300,600]),('wall_level','wall_level_bps',[0,3,5,8,13.000001]),('reclaim_ATR','decision_reclaim_ATR',[-100,-1,-.5,0,.5,100])]:
        for lo,hi in zip(edges,edges[1:]):
            for period,rows in [('old_fast',[r for r in old if r['p1_to_entry_seconds_exact'] is not None and r['p1_to_entry_seconds_exact']<600]),('new',new)]:
                z=[r for r in rows if r.get(field) is not None and lo<=r[field]<hi];slices.append({'feature':label,'lower':lo,'upper':hi,'period':period,**selected_metrics(z)})
    phasegroups=[]
    for period,rows in [('old_fast',[r for r in old if r['p1_to_entry_seconds_exact'] is not None and r['p1_to_entry_seconds_exact']<600]),('new',new)]:
        for broken in [False,True]:
            for reclaimed in [False,True]:
                z=[r for r in rows if r.get('formal_broken')==broken and r.get('decision_reclaimed')==reclaimed];phasegroups.append({'period':period,'broken':broken,'reclaimed':reclaimed,**selected_metrics(z)})
    regime=[{'period':p,'regime':reg,**selected_metrics([r for r in rr if r['decision_regime']==reg])} for p,rr in [('old',old),('new',new)] for reg in ['strong_up','strong_down','consolidation','transition']]
    links=[]
    for field in ['wall_ratio','wall_notional_usdt','wall_level_bps','wall_level_ATR','wall_age_at_scenario_seconds','p1_to_entry_seconds_exact','p1_to_p2_minutes','decision_reclaim_ATR','countertrend_return30_ATR','decision_ADX14','decision_ER48','relative_volatility']:
        for period,rr in [('old',old),('new',new)]:
            z=[r for r in rr if r.get(field) is not None and np.isfinite(r[field])]
            rho,p=spearmanr([r[field] for r in z],[r['net_bps'] for r in z]) if len(z)>3 and len({r[field] for r in z})>1 else (None,None)
            links.append({'period':period,'feature':field,'n':len(z),'spearman':rho,'iid_p_not_cluster_adjusted':p})
    windows=[];fast=sorted([r for r in old if r['p1_to_entry_seconds_exact'] is not None and r['p1_to_entry_seconds_exact']<600],key=lambda r:r['entry_ms']);n=len(new)
    for i in range(len(fast)-n+1):
        z=fast[i:i+n];windows.append({'start_id':z[0]['id'],'end_id':z[-1]['id'],'net':sum(r['net_usdt'] for r in z),'wins':sum(r['net_usdt']>0 for r in z)})
    summary={'cohorts':groups,'pairs':pairs,'slices':slices,'phase_groups':phasegroups,'regimes':regime,'feature_links':links,'historical_overlapping_fast_windows':windows,
             'historical_windows_at_least_as_bad_net_share':np.mean([w['net']<=sum(r['net_usdt'] for r in new) for w in windows]) if windows else None,
             'historical_window_warning':'Overlapping windows from reused history with a different pair/regime mix; empirical reference, NOT p-value.',
             'snapshot_runtime':snap['runtime_state'],'null_new_level_ids':[r['id'] for r in new if not r['snapshot_complete']],
             'accounting_max_error':max(abs(r['net_accounting_difference']) for r in new),'gross_max_error':max(abs(r['gross_formula_difference']) for r in new)}
    save('statistics.json',summary);export('new_trades.csv',new);export('pair_comparison.csv',[{'symbol':p['symbol'],**{'new_'+k:v for k,v in p['new'].items() if not isinstance(v,(dict,list))},'old_fast_n':p['old_fast']['n'],'old_fast_net':p['old_fast']['net_usdt']} for p in pairs]);export('slices.csv',slices)
    print('cohorts',[(x['period'],x['n'],x['wins'],round(x['net_usdt'],2)) for x in groups],flush=True)
    print('timer',life['opened_age_violation_ids'],'visible timeouts',life['timeout_unique_visible_lower_bound'],flush=True)
    print('filters new',[(x['rule'],x['accepted']['n'],round(x['accepted']['net_usdt'],2)) for x in fil['rows'] if x['period']=='new_diagnostic'],flush=True)


if __name__=='__main__':main()

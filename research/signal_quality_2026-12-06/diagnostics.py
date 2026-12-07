"""Post-hoc explanations, clearly separate from predeclared quality tests."""
from collections import defaultdict
from scipy.stats import rankdata
from core import *
from analyze_quality import selected_metrics,FEATURES,export


def main():
    old=read('old_enriched.json');new=read('trades_enriched.json')['closed'];fil=read('filter_results.json');cut=ms(fil['split_utc']);model=fil['models']['10']
    cohorts=[('old_fast',[r for r in old if r['p1_to_entry_seconds_exact'] is not None and r['p1_to_entry_seconds_exact']<600]),('new',new)]
    for r in old+new:
        unit=r['decision_ATR14'];r.update(p1_wall_ATR=r['point1_wall_bps']/unit if r['point1_wall_bps'] else None,p2_distance_ATR=r['point2_from1_bps']/unit if r['point2_from1_bps'] else None,SL_ATR=r['sl_bps']/unit,TP_ATR=r['tp_bps']/unit)
    scales=[]
    for symbol in PAIRS:
        for period,rows in cohorts:
            z=[r for r in rows if r['symbol']==symbol]
            scales.append({'symbol':symbol,'period':period,'n':len(z),**{k:float(np.median([r[k] for r in z if r.get(k) is not None])) if any(r.get(k) is not None for r in z) else None for k in ['decision_ATR14','p1_wall_ATR','p2_distance_ATR','SL_ATR','TP_ATR']}})
    cal=[]
    for period,rr in [('old_fit',[r for r in cohorts[0][1] if r['entry_ms']+21600000<=cut and r['close_ms']<=cut]),('old_reused_later',[r for r in cohorts[0][1] if r['entry_ms']>=cut]),('new',new)]:
        y=np.array([r['net_usdt']>0 for r in rr]);p=np.array([r['score_probability_10'] for r in rr]);ranks=rankdata(p);n1=int(y.sum());n0=len(y)-n1;auc=(ranks[y].sum()-n1*(n1+1)/2)/(n1*n0) if n1 and n0 else None
        X=np.array([[r[k] for k in FEATURES] for r in rr],float);z=(X-np.array(model['median']))/np.array(model['scale_IQR']);outside=np.any(np.abs(z)>3,axis=1)
        cal.append({'period':period,'n':len(rr),'predicted_win_mean':float(p.mean()),'observed_win_rate':float(y.mean()),'Brier':float(np.mean((p-y)**2)),'AUC':auc,'score_clip_boundary_outside_n':int(outside.sum()),'probability_min_max':[float(p.min()),float(p.max())],'note':'Calibration on one new UTC day is descriptive; fitting history reused.'})
    fit=[r for r in cohorts[0][1] if r['entry_ms']+21600000<=cut and r['close_ms']<=cut];explore=[]
    for q in [.1,.2]:
        threshold=float(np.quantile([r['p2_distance_ATR'] for r in fit],q))
        extra=[('old_fit',fit),('old_reused_later',[r for r in cohorts[0][1] if r['entry_ms']>=cut])]
        for period,rr in cohorts+extra:
            kept=[r for r in rr if r.get('p2_distance_ATR') is not None and r['p2_distance_ATR']>=threshold]
            explore.append({'period':period,'q':q,'threshold':threshold,'kept':selected_metrics(kept),'kept_ids':[r['id'] for r in kept],'excluded':selected_metrics([r for r in rr if r not in kept]),'status':'POST-HOC diagnostic motivated by observed volatility shift; no holdout validation or parameter recommendation'})
    labels=[];end=ms(snapshot()['identity']['snapshot_at'])
    for r in new:
        a=np.array(candles(r['symbol'],1));start=r['entry_ms'];T=start+1800000;z=a[(a[:,0]+60000>start)&(a[:,0]+60000<=T)];side=1 if r['side']=='long' else -1
        known=T<=end;reclaim=side*(z[:,4]-r['level_price'])>=0 if len(z) else np.array([]);ids=np.flatnonzero(reclaim[:-1]&reclaim[1:])+1 if len(reclaim)>1 else np.array([],int)
        adv=side*(z[:,4]-r['entry_fill'])/r['entry_fill']*10000<=-r['decision_ATR14'] if len(z) else np.array([]);bad=np.flatnonzero(adv)
        if not known:label='censored_30m'
        elif len(ids) and (not len(bad) or ids[0]<bad[0]):label='two_1m_reclaim_closes_first'
        elif len(bad):label='adverse_1ATR_close_before_reclaim'
        else:label='neither_within_30m'
        labels.append({'id':r['id'],'symbol':r['symbol'],'label':label,'future_30m_complete':known,'net_usdt':r['net_usdt'],'reclaim_confirm_end_ms':int(z[ids[0],0]+60000) if len(ids) else None,'adverse_1ATR_end_ms':int(z[bad[0],0]+60000) if len(bad) else None,'warning':'Future evaluation label only; 1m close sequence, not intraminute tick order.'})
    out={'scales':scales,'score_calibration':cal,'posthoc_geometric_gate':explore,'future_path_labels':labels,
         'labels_groups':[{'label':label,**selected_metrics([r for r in new if r['id'] in {x['id'] for x in labels if x['label']==label}])} for label in sorted({x['label'] for x in labels})],
         'old_extension_after_original323':selected_metrics([r for r in old if r['id'] not in {x['id'] for x in json.loads((ROOT/'research/audit7d_2026-12-03/trades_enriched.json').read_text())['closed']}])}
    save('diagnostics.json',out);export('geometry_scales.csv',scales);export('future_path_labels.csv',labels)
    save('trades_enriched.json',{'closed':new,'all_current':read('trades_enriched.json')['all_current']});save('old_enriched.json',old)
    print('calibration',cal,flush=True);print('posthoc geometric',[(r['period'],r['q'],r['kept']['n'],r['kept']['net_usdt']) for r in explore],flush=True)


if __name__=='__main__':main()

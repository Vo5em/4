"""Exposure constraints, minute-close equity and quantitative diagnostics."""
from study import *
def main():
    s=load('study_summary.json');rr=load('study_features.json');res=json.loads(gzip.decompress((OUT/'replay_results.json.gz').read_bytes()));res={k:{int(i):v for i,v in m.items()} for k,m in res.items()}
    closes={p['symbol']:{b[0]+60000:b[4] for b in json.loads(gzip.decompress((OUT/f"candles/{p['symbol']}_1m.json.gz").read_bytes()))['candles']} for p in s['pairs']}
    names=list(dict.fromkeys(['CURRENT',*s['selections'].values(),'TIME15','MIRROR_CURRENT','TRAIL_075_05ATR','PAIR_FORWARD','PAIR_FULL_OPTIMISTIC_FIT']))
    def gate(name,optimistic=False):
        accepted=[];blocked=[];ongoing={}
        for r in rr:
            prior=ongoing.get(r['symbol']);x=res[name][r['id']]
            if prior and prior>=r['open_ms']:blocked.append(r['id']);continue
            accepted.append(r)
            ongoing[r['symbol']]=ms(s['data_cutoff']) if x['unknown'] else x['best']['bar_start'] if optimistic else x['worst']['exit_ms']
        return {'accepted_n':len(accepted),'blocked_ids':blocked,'result':aggregate(accepted,res[name])}
    def equity(name):
        # Liquidation equity at minute closes, not an intrabar maximum drawdown.
        out={}
        for case in ['worst','best']:
            start=min(r['open_ms'] for r in rr)//60000*60000+60000
            stop=min(ms(s['data_cutoff']),max(res[name][r['id']]['latest_label_ms'] for r in rr));peak=0;dd=0;path=[]
            for t in range(start,stop+60000,60000):
                pnl=0
                for r in rr:
                    if r['open_ms']>t:continue
                    x=res[name][r['id']]
                    if not x['unknown'] and x[case]['exit_ms']<=t:pnl+=x[case]['net'];continue
                    price=closes[r['symbol']].get(t)
                    if price is None:continue
                    direction=(1 if r['side']=='long' else -1)*(-1 if name=='MIRROR_CURRENT' else 1)
                    pnl+=r['notional']*(price/r['fill']-1)*direction-r['entry_fee']-r['notional']*price/r['fill']*r['rate']
                peak=max(peak,pnl);dd=max(dd,peak-pnl)
                if t%300000==0:path.append([t,pnl])
            out[case]={'minute_close_liquidation_MDD':dd,'terminal_including_unresolved_MTM':pnl,'plot_path_5m':path}
        return out
    extras={name:{'same_pair_gate_conservative':gate(name),'same_pair_gate_optimistic_exit_time':gate(name,True),'minute_equity':equity(name),'alternative_exit_after_original_n':sum(not res[name][r['id']]['unknown'] and res[name][r['id']]['worst']['exit_ms']>r['close_ms']+60000 for r in rr),'unknown_ids':[r['id'] for r in rr if res[name][r['id']]['unknown']]} for name in names}
    raw=json.loads(next(OUT.glob('database_snapshot*')).read_text(encoding='utf-8'));nulls={};
    for k in ['historical_level_price','historical_level_type','historical_level_status','historical_level_detected_at','wall_level_distance_bps','strategy_metadata']:nulls[k]=sum(t.get(k) is None for t in raw['virtual_trades'] if t['status']=='closed')
    loss=[r for r in rr if r['profit_usdt']<0];thresholds={str(x):{'lower':sum(r['market_mfe_tp_lower']>=x for r in loss),'upper':sum(r['market_mfe_tp_upper']>=x for r in loss)} for x in [.25,.5,.75,.9,.95]}
    direction_rows={side:actual([r for r in rr if r['side']==side]) for side in ['long','short']}
    entry_cost=sum(r['notional']*r['entry_signed_gap_bps']/10000 for r in rr)
    correlation_groups={'overlap_any':actual([r for r in rr if r['open_positions_before']>0]),'alone':actual([r for r in rr if r['open_positions_before']==0]),'correlated_same_side':actual([r for r in rr if r['correlated_same_side_before']]),'repeat_level_60min':actual([r for r in rr if r['repeat_level_60min']])}
    # Descriptive, not filtered rules selected from correlations.
    correlations={}
    for f in ['scale','wall_ratio','wall_notional','wall_level_ATR','entry_signed_gap_bps','p1_entry_seconds']:
        a=[r[f] for r in rr];v=spearmanr(a,[r['profit_usdt'] for r in rr]);correlations[f]={'rho':float(v.statistic),'unadjusted_p':float(v.pvalue)}
    current_exp=s['actual']['expectancy'];mirror=res['MIRROR_CURRENT'];split_time=ms(s['split']['boundary'])
    cross_direction_mirror={side:{'all':aggregate([r for r in rr if r['side']==side],mirror),'holdout':aggregate([r for r in rr if r['side']==side and r['open_ms']>=split_time],mirror)} for side in ['long','short']}
    summary={'model_portfolios':extras,'null_columns':nulls,'loss_MFE_TP_thresholds':thresholds,'sides':direction_rows,'entry_gap_cost_USDT_first_order':entry_cost,'nonzero_entry_gaps':sum(abs(r['entry_signed_gap_bps'])>1e-8 for r in rr),'maximum_open_at_recorded_entry':max(r['open_positions_before']+1 for r in rr),'position_groups':correlation_groups,'correlations':correlations,'mirrored_by_original_side':cross_direction_mirror,'median_MFE_ATR_lower':q([r['mfe_ATR_lower'] for r in rr]),'median_MAE_ATR_lower':q([r['mae_ATR_lower'] for r in rr]),'largest_MFE_recording_gap_ids':[r['id'] for r in rr if r['MFE_metadata_under_market_lower']>r['tick_bps']*1.1],'actual_window':[min(r['opened_at'] for r in rr),max(r['closed_at'] for r in rr)],'cohort_days':(max(r['close_ms'] for r in rr)-min(r['open_ms'] for r in rr))/86400000}
    summary['category_model_effects']={name:{g:{'replay':aggregate([r for r in rr if r['group']==g],res[name]),'delta_to_current_lower':aggregate([r for r in rr if r['group']==g],res[name])['lower']['net']-aggregate([r for r in rr if r['group']==g],res['CURRENT'])['lower']['net']} for g in ['A','B','C','U']} for name in ['TIME15','FIX_05ATR','BE_05ATR','TRAIL_075_05ATR','PARTIAL50_05ATR','TP0.75_SL2','MIRROR_CURRENT']}
    csvrows=[]
    for name in res:
        vv=aggregate(rr,res[name]);csvrows.append({'model':name,'known':vv['known'],'unknown':vv['unknown'],'ambiguous':vv['ambiguous'],**{case+'_'+k:v for case in ['lower','upper'] for k,v in vv[case].items()},**{f+'_net_lower':aggregate(rr,res[name],f)['lower']['net'] for f in ['mixed_net','taker_net','slip1_net','slip2_net']}})
    with (OUT/'all_model_metrics.csv').open('w',encoding='utf-8-sig',newline='') as f:w=csv.DictWriter(f,fieldnames=csvrows[0]);w.writeheader();w.writerows(csvrows)
    flat=[{k:v for k,v in r.items() if not isinstance(v,(dict,list))} for r in rr]
    with (OUT/'all_ATR_trades.csv').open('w',encoding='utf-8-sig',newline='') as f:w=csv.DictWriter(f,fieldnames=list(dict.fromkeys(k for r in flat for k in r)));w.writeheader();w.writerows(flat)
    save('supplement.json',summary);print(json.dumps({k:v for k,v in summary.items() if k not in ['model_portfolios','category_model_effects']},ensure_ascii=False,indent=2))
if __name__=='__main__':main()

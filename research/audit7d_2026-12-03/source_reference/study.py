"""Causal normalisation study, independent of trading implementation.

All scales use completed candles. Future prices are evaluation labels only.
Prototype extrema confirmation is at t+3; its unit is frozen at t-1.
"""
from datetime import datetime,timezone
import gzip,json,math,sys,warnings
from pathlib import Path
from collections import Counter
import numpy as np
import pandas as pd
from scipy.stats import spearmanr

OUT=Path(__file__).resolve().parent
PAIRS='1000PEPEUSDT ADAUSDT APTUSDT ARBUSDT AVAXUSDT BTCUSDT DOGEUSDT DOTUSDT LINKUSDT LTCUSDT NEARUSDT OPUSDT SOLUSDT SUIUSDT XRPUSDT'.split()
MODELS=['bps','ATR14','ATR42','STD48','MedTR48','Q80TR7d','GeoATRMed']
RESET_FIELDS={'balance_usdt','initial_balance_usdt','engine_mode','initialized','cancelled_trade_count','last_cancelled_cleanup_at','last_cancelled_cleanup_deleted','updated_at','max_open_trades'}


def parse(v):return datetime.fromisoformat(v.replace('Z','+00:00')).astimezone(timezone.utc)
def ms(v):return int(parse(v).timestamp()*1000)
def decode(v):return json.loads(v) if isinstance(v,str) else v
def clean(v):
    if isinstance(v,dict):return {str(k):clean(x) for k,x in v.items()}
    if isinstance(v,(list,tuple,np.ndarray)):return [clean(x) for x in v]
    if isinstance(v,(np.floating,float)):return float(v) if np.isfinite(v) else None
    if isinstance(v,(np.integer,)):return int(v)
    if isinstance(v,(np.bool_,)):return bool(v)
    return v
def save(name,data):
    (OUT/name).write_text(json.dumps(clean(data),ensure_ascii=False,indent=2,allow_nan=False),encoding='utf-8')
def load(s,i):return json.loads(gzip.decompress((OUT/'candles'/f'{s}_{i}m.json.gz').read_bytes()))['candles']
def wilder(values,n):
    x=np.asarray(values,float);result=np.full(len(x),np.nan)
    if len(x)>=n:
        result[n-1]=np.mean(x[:n])
        for i in range(n,len(x)):result[i]=result[i-1]+(x[i]-result[i-1])/n
    return result


def features(raw):
    f=pd.DataFrame(raw,columns=['ms','open','high','low','close','volume','turnover'])
    f['end_ms']=f.ms+300000
    prev=f.close.shift(1).fillna(f.close.iloc[0])
    tr=np.maximum(f.high-f.low,np.maximum(abs(f.high-prev),abs(f.low-prev)))
    f['TR_bps']=tr/prev*10000
    f['ret_bps']=np.log(f.close/prev)*10000
    f['bps']=1.
    f['ATR14']=wilder(tr.to_numpy(),14)/f.close*10000
    f['ATR42']=wilder(tr.to_numpy(),42)/f.close*10000
    f['STD48']=f.ret_bps.rolling(48).std(ddof=0)
    f['MedTR48']=f.TR_bps.rolling(48).median()
    f['Q80TR7d']=f.TR_bps.rolling(2016).quantile(.8)
    f['GeoATRMed']=np.sqrt(f.ATR14*f.MedTR48)
    f['MedTR288']=f.TR_bps.rolling(288).median()
    f['RMS48']=np.sqrt(f.ret_bps.pow(2).rolling(48).mean())
    f['ER48']=abs(f.ret_bps.rolling(48).sum())/f.ret_bps.abs().rolling(48).sum().replace(0,np.nan)
    f['direction48']=np.sign(f.ret_bps.rolling(48).sum())
    # These outcomes are never fed back into their own denominator.
    highs=np.maximum.reduce([f.high.shift(-j).to_numpy() for j in (1,2,3)])
    lows=np.minimum.reduce([f.low.shift(-j).to_numpy() for j in (1,2,3)])
    f['future3_bps']=np.maximum(highs-f.close,f.close-lows)/f.close*10000
    f['nextTR_bps']=f.TR_bps.shift(-1)
    f['impulse']=f.TR_bps>5*f.MedTR48.shift(1)
    f['date']=pd.to_datetime(f.end_ms,unit='ms',utc=True).dt.strftime('%Y-%m-%d')
    return f


def candidate_rows(f,symbol):
    h=f.high.to_numpy();l=f.low.to_numpy();c=f.close.to_numpy();n=len(f)
    prior_high=pd.Series(h).shift(1).rolling(3).max().to_numpy()
    prior_low=pd.Series(l).shift(1).rolling(3).min().to_numpy()
    forward_high=np.maximum.reduce([pd.Series(h).shift(-j).to_numpy() for j in (1,2,3)])
    forward_low=np.minimum.reduce([pd.Series(l).shift(-j).to_numpy() for j in (1,2,3)])
    result=[]
    for side,mask in [('support',(l<prior_low)&(forward_low>=l)),('resistance',(h>prior_high)&(forward_high<=h))]:
        for i in np.flatnonzero(mask):
            if i<2017 or i+51>=n:continue
            anchor=l[i] if side=='support' else h[i]
            reaction=(c[i+3]-anchor)/anchor*10000 if side=='support' else (anchor-c[i+3])/anchor*10000
            if reaction<=0:continue
            row={'symbol':symbol,'index':int(i),'pivot_end_ms':int(f.end_ms.iloc[i]),
                 'confirmed_ms':int(f.end_ms.iloc[i+3]),'evaluation_end_ms':int(f.end_ms.iloc[i+51]),
                 'side':side,'level':float(anchor),'reaction_bps':float(reaction),'ER48':f.ER48.iloc[i-1],
                 'direction48':f.direction48.iloc[i-1],'date':f.date.iloc[i+3]}
            for name in MODELS:row[name]=float(f[name].iloc[i-1])
            # Same absolute benchmark for every model: current bot's 2 closes,
            # 20 bps. This is not a ground-truth profitable/unprofitable label.
            for horizon in (12,48):
                path=c[i+4:i+4+horizon]
                beyond=path<anchor*(1-.002) if side=='support' else path>anchor*(1+.002)
                row[f'break20_{horizon}']=bool(np.any(beyond[:-1]&beyond[1:]))
                beyond0=path<anchor if side=='support' else path>anchor
                row[f'break0_{horizon}']=bool(np.any(beyond0[:-1]&beyond0[1:]))
            result.append(row)
    result.sort(key=lambda r:r['confirmed_ms'])
    # Pair-specific empirical rarity, based only on PREVIOUS confirmed events.
    from bisect import bisect_left,bisect_right,insort
    from collections import deque
    past=deque();ordered=[];ready=0
    for r in result:
        anchor=r['pivot_end_ms']-300000
        # Freeze the empirical reference BEFORE the pivot candle, just like
        # all price units. Other events confirmed during its 3-bar reaction
        # must not enter this candidate's reference distribution.
        while ready<len(result) and result[ready]['confirmed_ms']<=anchor:
            prior=result[ready]
            insort(ordered,prior['reaction_bps']);past.append((prior['confirmed_ms'],prior['reaction_bps']));ready+=1
        while past and past[0][0]<anchor-28*86400000:
            _,v=past.popleft();ordered.pop(bisect_left(ordered,v))
        r['reaction_percentile_28d']=(bisect_left(ordered,r['reaction_bps'])/len(ordered)) if len(ordered)>=100 else np.nan
        r['reference_cutoff_ms']=anchor
    return result


def bootstrap_cv_ci(daily,seed=734):
    # Resample entire UTC days jointly across pairs to retain common shocks.
    matrix=daily.to_numpy();rng=np.random.default_rng(seed);n=len(matrix)
    values=[]
    for _ in range(300):
        mean=np.nanmean(matrix[rng.integers(0,n,n)],axis=0)
        values.append(np.std(mean)/np.mean(mean) if np.mean(mean)>0 else np.nan)
    return np.nanquantile(values,[.025,.975]).tolist()


def market_comparison(frames,start,cut,end):
    summaries=[];pair_metrics=[];daily_tables={};regimes=[]
    warm=start+28*86400000
    er_training=np.concatenate([f.loc[(f.end_ms>=warm)&(f.end_ms+900000<=cut),'ER48'].dropna().to_numpy()[::12] for f in frames.values()])
    er_high=float(np.quantile(er_training,.75))
    for model in MODELS:
        training=[]
        for symbol,f in frames.items():
            mask=(f.end_ms>=warm)&(f.end_ms+900000<=cut)
            training.append((f.loc[mask,'future3_bps']/f.loc[mask,model]).dropna().to_numpy())
        threshold=float(np.quantile(np.concatenate(training),.9))
        per=[];daily=[]
        for symbol,f in frames.items():
            mask=(f.end_ms>=cut)&(f.end_ms+900000<=end)
            z=f.loc[mask,'future3_bps']/f.loc[mask,model]
            z=z.replace([np.inf,-np.inf],np.nan).dropna()
            vals=z.to_numpy();row={'symbol':symbol,'model':model,'holdout_n':len(vals),
                'median_future3':float(np.median(vals)),'q90_future3':float(np.quantile(vals,.9)),
                'tail_rate':float(np.mean(vals>threshold)),'training_q90_threshold':threshold}
            per.append(row);pair_metrics.append(row)
            daily_frame=pd.DataFrame({'date':f.loc[z.index,'date'],'exceeded':vals>threshold})
            daily.append(daily_frame.groupby('date').exceeded.mean().rename(symbol))
            for label,m in [('trend',f.loc[z.index,'ER48']>=er_high),('nontrend',f.loc[z.index,'ER48']<er_high)]:
                q=z[m.to_numpy()]
                regimes.append({'model':model,'symbol':symbol,'regime':label,'n':len(q),'median_future3':float(q.median()),'tail_rate':float((q>threshold).mean())})
        med=np.array([r['median_future3'] for r in per]);q90=np.array([r['q90_future3'] for r in per]);rates=np.array([r['tail_rate'] for r in per])
        daily_matrix=pd.concat(daily,axis=1)
        daily_tables[model]=daily_matrix
        summaries.append({'model':model,'pair_median_max_min':float(med.max()/med.min()),
            'pair_q90_max_min':float(q90.max()/q90.min()),'tail_rate_cv':float(rates.std()/rates.mean()),
            'tail_rate_min':float(rates.min()),'tail_rate_max':float(rates.max()),
            'tail_rate_cv_day_bootstrap_95':bootstrap_cv_ci(daily_matrix),'threshold_train_q90':threshold})
    return {'summary':summaries,'by_pair':pair_metrics,'by_regime':regimes,'er48_train_q75':er_high}


def candidate_comparison(candidates,start,cut,end,er_high):
    f=pd.DataFrame(candidates)
    train=(f.confirmed_ms>=start+28*86400000)&(f.evaluation_end_ms<=cut)
    test=(f.confirmed_ms>=cut)&(f.evaluation_end_ms<=end)
    train_thresholds={model:float((f.loc[train,'reaction_bps']/f.loc[train,model]).quantile(.7)) for model in MODELS}
    report=[];sensitivity=[];pair=[];selected_ids={}
    for model in MODELS+['ReactionCDF28d']:
        score=f.reaction_percentile_28d if model=='ReactionCDF28d' else f.reaction_bps/f[model]
        threshold=.7 if model=='ReactionCDF28d' else train_thresholds[model]
        for split,mask in [('train',train),('holdout',test)]:
            selected=f[mask&(score>=threshold)].copy()
            selected['countertrend_highER']=(selected.ER48>=er_high)&(((selected.side=='support')&(selected.direction48<0))|((selected.side=='resistance')&(selected.direction48>0)))
            report.append({'model':model,'split':split,'threshold':threshold,'candidate_count':len(selected),
                'eligible_candidates':int((mask&score.notna()).sum()),'break20_1h':selected.break20_12.mean(),
                'break20_4h':selected.break20_48.mean(),'break0_4h':selected.break0_48.mean(),
                'countertrend_n':int(selected.countertrend_highER.sum()),
                'break20_4h_countertrend':selected.loc[selected.countertrend_highER,'break20_48'].mean(),
                'break20_4h_other':selected.loc[~selected.countertrend_highER,'break20_48'].mean()})
            if split=='holdout':
                selected_ids[model]=selected.index.tolist()
                for symbol,g in selected.groupby('symbol'):
                    pair.append({'model':model,'symbol':symbol,'n':len(g),'break20_4h':g.break20_48.mean()})
        for factor in (.8,1,1.2):
            t=(.7+(factor-1)*.25) if model=='ReactionCDF28d' else threshold*factor
            g=f[test&(score>=t)]
            sensitivity.append({'model':model,'factor':factor,'threshold':t,'n':len(g),'break20_4h':g.break20_48.mean()})
    # Day-block CIs, candidate failures are clustered, not IID Bernoulli.
    cis=[];rng=np.random.default_rng(557)
    days=sorted(f.loc[test,'date'].unique())
    for model,ids in selected_ids.items():
        g=f.loc[ids].groupby('date').break20_48.agg(['sum','count']).reindex(days,fill_value=0)
        arr=g.to_numpy();rates=[]
        for _ in range(300):
            sample=arr[rng.integers(0,len(arr),len(arr))]
            rates.append(sample[:,0].sum()/sample[:,1].sum() if sample[:,1].sum() else np.nan)
        cis.append({'model':model,'break20_4h_day_bootstrap_95':np.nanquantile(rates,[.025,.975]).tolist()})
    return {'summary':report,'sensitivity':sensitivity,'by_pair':pair,'holdout_confidence':cis,
            'all_candidates':len(f),'training_eligible':int(train.sum()),'holdout_eligible':int(test.sum())}


def synthetic_response():
    n=4400;shock=2400
    results={}
    for kind in ('single_wick','persistent_range_and_returns_step'):
        ret=np.where(np.arange(n)%2,5.,-5.)
        if kind!='single_wick':ret[shock:]*=3
        close=100*np.exp(np.cumsum(ret)/10000)
        tr=np.full(n,20.)
        if kind=='single_wick':tr[shock]=400
        else:tr[shock:]=60
        series=pd.Series(tr);r=pd.Series(ret)
        scales={'ATR14':wilder(tr,14),'ATR42':wilder(tr,42),'STD48':r.rolling(48).std(ddof=0).to_numpy(),
                'MedTR48':series.rolling(48).median().to_numpy(),'Q80TR7d':series.rolling(2016).quantile(.8).to_numpy()}
        scales['GeoATRMed']=np.sqrt(scales['ATR14']*scales['MedTR48'])
        by={}
        for name,scale in scales.items():
            base=scale[shock-1];normal=scale/base
            target=3. if kind!='single_wick' else 1.
            response=normal[shock:shock+700]
            by[name]={'immediate_factor':response[0],'peak_factor_first_48':max(response[:48]),
                'bars_to_90pct_new_scale':int(np.flatnonzero(response>=2.7)[0]) if kind!='single_wick' and np.any(response>=2.7) else None,
                'trajectory':normal[shock-12:shock+101].tolist()}
        results[kind]=by
    return results


def trade_analysis(data,frames):
    closed=sorted([r for r in data['virtual_trades'] if r['status']=='closed'],key=lambda r:(r['closed_at'],r['id']))
    minute={s:pd.DataFrame(load(s,1),columns=['ms','open','high','low','close','volume','turnover']) for s in {r['symbol'] for r in closed}}
    trade_rows=[]
    def idx_before(f,stamp):return int(np.searchsorted(f.end_ms.to_numpy(),stamp,side='right')-1)
    for r in closed:
        meta=decode(r['strategy_metadata']);scenario=(meta or {}).get('scenario') or {}
        f=frames[r['symbol']];anchor=ms(scenario.get('created_at') or r['created_at']);i=idx_before(f,anchor)
        unit_source='scenario.created_at' if scenario else 'PENDING.created_at (scenario time unavailable)'
        row={'id':r['id'],'symbol':r['symbol'],'opened_at':r['opened_at'],'closed_at':r['closed_at'],'side':r['side'],
             'net_usdt':float(r['profit_usdt']),'win':float(r['profit_usdt'])>0,
             'position_notional_usdt':float(r['position_notional_usdt'] or r['stake_usdt']),
             'metadata_present':bool(scenario),'unit_anchor_source':unit_source,
             'unit_last_closed_end_ms':int(f.end_ms.iloc[i]),'unit_anchor_ms':anchor,
             'mfe_bps_db':(meta or {}).get('mfe_bps'),'mae_bps_db':(meta or {}).get('mae_bps'),
             'wall_ratio':float(r['wall_ratio']),'wall_notional_usdt':float(r['wall_size'])}
        assert row['unit_last_closed_end_ms']<=anchor
        row['net_bps_on_notional']=row['net_usdt']/row['position_notional_usdt']*10000
        row['fees_usdt']=float(r['entry_fee_usdt'] or 0)+float(r['exit_fee_usdt'] or 0)
        row['regime_ER48']=f.ER48.iloc[i]
        row['unit_bps']={m:float(f[m].iloc[i]) for m in MODELS}
        row['p1_wall_bps_db']=abs(float(scenario['point_1'])-float(r['wall_price']))/float(r['wall_price'])*10000 if scenario else None
        row['p2_from_p1_bps_db']=abs(float(scenario['point_2'])-float(scenario['point_1']))/float(scenario['point_1'])*10000 if scenario else None
        row['wall_level_bps_db']=float(r['wall_level_distance_bps']) if r.get('wall_level_distance_bps') is not None else None
        row['tp_bps_db']=float(r['take_profit_bps']);row['sl_bps_db']=float(r['stop_loss_bps'])
        row['normalised']={}
        for m in MODELS:
            u=row['unit_bps'][m]
            row['normalised'][m]={k:(row[k]/u if row.get(k) is not None and u>0 else None) for k in ('p1_wall_bps_db','p2_from_p1_bps_db','wall_level_bps_db','tp_bps_db','sl_bps_db','mfe_bps_db','mae_bps_db')}
        if scenario and r.get('historical_level_price'):
            bars=minute[r['symbol']];stop=ms(r['opened_at']);begin=anchor;level=float(r['historical_level_price'])
            fully=bars[(bars.ms>=begin)&(bars.ms+60000<=stop)]
            covering=bars[(bars.ms+60000>begin)&(bars.ms<=stop)]
            def depth(g):
                if len(g)==0:return None
                return max(0,(level-g.low.min())/level*10000) if r['side']=='long' else max(0,(g.high.max()-level)/level*10000)
            row['preentry_depth_lower_bps_candles']=depth(fully)
            row['preentry_depth_upper_bps_candles']=depth(covering)
        trade_rows.append(row)
    split=int(len(trade_rows)*.7)
    for j,r in enumerate(trade_rows):r['descriptive_split']='earlier70' if j<split else 'later30'
    def metrics(g):
        pnl=np.array([r['net_usdt'] for r in g]);equity=np.r_[0,np.cumsum(pnl)]
        return {'n':len(g),'net_usdt':pnl.sum(),'mean_net_usdt':pnl.mean() if len(g) else None,
                'win_rate':np.mean(pnl>0) if len(g) else None,'fees_usdt':sum(r['fees_usdt'] for r in g),
                'closed_history_max_drawdown_usdt':np.max(np.maximum.accumulate(equity)-equity)}
    groups={'all':metrics(trade_rows),'earlier70':metrics(trade_rows[:split]),'later30':metrics(trade_rows[split:]),
            'first_available_before_last50':metrics(trade_rows[:-50]),'last50':metrics(trade_rows[-50:])}
    by_pair=[{'symbol':s,**metrics([r for r in trade_rows if r['symbol']==s])} for s in PAIRS]
    correlations=[];quartiles=[]
    for model in ['ATR14','STD48','MedTR48','Q80TR7d','GeoATRMed']:
        for feature in ('wall_level_bps_db','p1_wall_bps_db','p2_from_p1_bps_db'):
            subset=[r for r in trade_rows if r['normalised'][model][feature] is not None]
            if len(subset)>5:
                x=[r['normalised'][model][feature] for r in subset];y=[r['net_bps_on_notional'] for r in subset]
                correlations.append({'model':model,'feature':feature,'n':len(subset),'spearman_with_net_bps':float(spearmanr(x,y).statistic)})
        earlier=[r for r in trade_rows[:split] if r['normalised'][model]['p1_wall_bps_db'] is not None]
        later=[r for r in trade_rows[split:] if r['normalised'][model]['p1_wall_bps_db'] is not None]
        if earlier:
            cuts=np.quantile([r['normalised'][model]['p1_wall_bps_db'] for r in earlier],[.25,.5,.75])
            for q in range(4):
                g=[r for r in later if int(np.searchsorted(cuts,r['normalised'][model]['p1_wall_bps_db'],side='right'))==q]
                quartiles.append({'model':model,'p1_quartile_train_cutpoints':cuts.tolist(),'quartile':q+1,**metrics(g)})
    return {'trades':trade_rows,'metrics':groups,'by_pair':by_pair,'correlations':correlations,'later30_p1_quartiles':quartiles}


def main():
    warnings.filterwarnings('ignore',category=RuntimeWarning)
    data=json.loads(sorted(OUT.glob('database_snapshot_*.json'))[-1].read_text(encoding='utf-8'))
    manifest=json.loads((OUT/'candle_manifest.json').read_text(encoding='utf-8'))
    start,cut,end=manifest['start_ms'],manifest['holdout_start_ms'],manifest['end_ms']
    frames={};market_by_pair=[];periods=[];candidates=[]
    for symbol in PAIRS:
        cache=OUT/f'features_{symbol}.pkl.gz'
        f=pd.read_pickle(cache,compression='gzip') if '--reuse-features' in sys.argv and cache.exists() else features(load(symbol,5))
        frames[symbol]=f
        f.to_pickle(OUT/f'features_{symbol}.pkl.gz',compression='gzip')
        valid=f[f.end_ms>=start+28*86400000]
        atr=valid.ATR14
        market_by_pair.append({'symbol':symbol,'bars':len(f),'ATR14_p10':atr.quantile(.1),'ATR14_median':atr.median(),'ATR14_p90':atr.quantile(.9),
                              'ATR14_p90_p10':atr.quantile(.9)/atr.quantile(.1),'impulse_rate_TR_gt5_previous_MedTR48':valid.impulse.mean(),
                              'ATR_med_ratio_p99':(valid.ATR14/valid.MedTR48).quantile(.99),
                              'one_ATR_below_simulated_fee_floor_rate':(atr<7.2026).mean()})
        for period in range(4):
            g=f[(f.end_ms>=start+period*30*86400000)&(f.end_ms<start+(period+1)*30*86400000)]
            periods.append({'symbol':symbol,'period':period+1,'start_ms':start+period*30*86400000,'ATR14_median':g.ATR14.median(),'ATR14_p90':g.ATR14.quantile(.9),'bars':len(g)})
        candidates+=candidate_rows(f,symbol)
        print('features/candidates',symbol,len(f),flush=True)
    market=market_comparison(frames,start,cut,end)
    candidates_report=candidate_comparison(candidates,start,cut,end,market['er48_train_q75'])
    trades=trade_analysis(data,frames)
    save('market_comparison.json',{'start_ms':start,'holdout_start_ms':cut,'end_ms':end,'warmup_days':28,
                                  'by_pair_volatility':market_by_pair,'periods':periods,**market})
    save('candidate_comparison.json',candidates_report)
    (OUT/'candidate_events.json.gz').write_bytes(gzip.compress(json.dumps(clean(candidates),separators=(',',':'),allow_nan=False).encode()))
    save('trade_analysis.json',trades)
    save('synthetic_response.json',synthetic_response())
    print('market',clean(market['summary']))
    print('candidate holdout',clean([r for r in candidates_report['summary'] if r['split']=='holdout']))
    print('trades',clean(trades['metrics']))


if __name__=='__main__':main()

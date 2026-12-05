"""Per-instrument frozen-entry exit study. Not an alternative-strategy backtest.

Minute bars do not determine tick ordering. Return conditional threshold-fill
ranges, partial-entry-minute possibilities and explicit right-censoring.
"""
from decimal import Decimal,ROUND_CEILING,ROUND_FLOOR
from collections import defaultdict
from core import *


def levels(r,tp,sl):
    fill=Decimal(str(r['entry_fill']));tick=Decimal(str(r['tick_size']));tp=Decimal(str(tp))/10000;sl=Decimal(str(sl))/10000
    def rounded(p,up):return float((p/tick).to_integral_value(rounding=ROUND_CEILING if up else ROUND_FLOOR)*tick)
    if r['side']=='long':return rounded(fill*(1+tp),True),rounded(fill*(1-sl),False)
    return rounded(fill*(1-tp),False),rounded(fill*(1+sl),True)


def net_at(r,price,slip=0.):
    N=r['notional_usdt'];ratio=price/r['entry_fill'];gross=N*(ratio-1)*(1 if r['side']=='long' else -1);fees=r['entry_fee_usdt']+N*ratio*r['fee_rate'];cost=N*(1+ratio)*slip/10000
    return gross-fees-cost


def simulate(r,bars,tp,sl,hours=24):
    T,S=levels(r,tp,sl);t=r['entry_ms'];horizon=t+hours*3600000;times=bars[:,0];complete=horizon<=times[-1]+60000
    direction=1 if r['side']=='long' else -1
    full=bars[(times>=t)&(times+60000<=horizon)];partial=bars[(times<t)&(times+60000>t)]
    candidates=[];partial_hits=[];outcomes=[];censored=False;dual=False;last_exit=None
    if len(full):
        hitT=(full[:,2]>=T) if direction==1 else (full[:,3]<=T);hitS=(full[:,3]<=S) if direction==1 else (full[:,2]>=S);ids=np.flatnonzero(hitT|hitS)
        if len(ids):
            at=int(ids[0]);bar=full[at];last_exit=int(bar[0]+60000)
            # A gap is priced at bar open; otherwise threshold fills are an
            # explicit approximation to ticker-based virtual execution.
            if direction*(bar[1]-T)>=0:outcomes=[float(bar[1])]
            elif direction*(bar[1]-S)<=0:outcomes=[float(bar[1])]
            else:
                if hitT[at]:outcomes.append(T)
                if hitS[at]:outcomes.append(S)
                dual=bool(hitT[at] and hitS[at])
        else:censored=True;outcomes=[T,S]
    else:censored=True;outcomes=[T,S]
    entry_bar_consistent=True
    if len(partial):
        bar=partial[0];entry_bar_consistent=bar[3]-r['tick_size']<=r['entry_fill']<=bar[2]+r['tick_size']
        if (bar[2]>=T if direction==1 else bar[3]<=T):partial_hits.append(T)
        if (bar[3]<=S if direction==1 else bar[2]>=S):partial_hits.append(S)
    outcomes+=partial_hits
    nets=[net_at(r,x) for x in outcomes];stress=[net_at(r,x,3) for x in outcomes]
    return {'id':r['id'],'tp_bps':tp,'sl_bps':sl,'tp_price':T,'sl_price':S,'horizon_hours':hours,'complete_horizon':complete,'lower_net':min(nets),'upper_net':max(nets),'lower_net_slip3':min(stress),'upper_net_slip3':max(stress),'ambiguous':len(set(round(x,10) for x in outcomes))>1,'dual_touch_full_bar':dual,'partial_entry_minute_possible_exit':bool(partial_hits),'right_censored':censored,'entry_bar_consistent':bool(entry_bar_consistent),'latest_exit_bar_end_ms':last_exit,'close_day_utc':r['close_day_utc'],'entry_day_utc':iso(t)[:10],'entry_ms':t,'actual_net':r['net_usdt']}


def summary(rows):
    n=len(rows)
    return {'n':n,'lower_net':sum(r['lower_net'] for r in rows),'upper_net':sum(r['upper_net'] for r in rows),'mean_lower':np.mean([r['lower_net'] for r in rows]) if n else None,'mean_upper':np.mean([r['upper_net'] for r in rows]) if n else None,'lower_net_slip3':sum(r['lower_net_slip3'] for r in rows),'upper_net_slip3':sum(r['upper_net_slip3'] for r in rows),'ambiguous_share':np.mean([r['ambiguous'] for r in rows]) if n else None,'censored_share':np.mean([r['right_censored'] for r in rows]) if n else None,'entry_days':len({r['entry_day_utc'] for r in rows}),'actual_net_same_cohort':sum(r['actual_net'] for r in rows),'lower_win_rate':np.mean([r['lower_net']>0 for r in rows]) if n else None,'upper_win_rate':np.mean([r['upper_net']>0 for r in rows]) if n else None}


def main():
    data=read('trades_enriched.json')['closed'];snap=snapshot();start=ms(RESET);end=ms(snap['identity']['snapshot_at']);cut=int(start+.7*(end-start));settings={r['symbol']:r for r in snap['trading_pairs']};allgrids=[];proposals=[];records=[]
    for symbol in PAIRS:
        rr=sorted([r for r in data if r['symbol']==symbol],key=lambda r:r['entry_ms']);bars=np.array(candles(symbol,1));f=frame(symbol);p=settings[symbol];baseTP=float(p['false_breakout_take_profit_bps']);baseSL=float(p['false_breakout_stop_loss_bps']);configs=[]
        for i,a in enumerate([.75,1,1.25,1.5]):
            for j,b in enumerate([.75,1,1.25]):configs.append({'id':f'pair_{i}_{j}','family':'individual','i':i,'j':j,'tp':baseTP*a,'sl':baseSL*b,'tp_factor':a,'sl_factor':b})
        for tp,sl in [[50,30],[75,40],[100,50]]:configs.append({'id':f'fixed_{tp}_{sl}','family':'universal_control','tp':tp,'sl':sl})
        for tp in [2,3,4]:
            for sl in [1,1.5,2]:configs.append({'id':f'ATR_{tp}_{sl}','family':'ATR_control','tp':tp,'sl':sl})
        variants={}
        for cfg in configs:
            variants[cfg['id']]=[]
            for r in rr:
                j=before(f,r['entry_ms']);unit=float(f.ATR14.iloc[j]);tp=cfg['tp']*unit if cfg['family']=='ATR_control' else cfg['tp'];sl=cfg['sl']*unit if cfg['family']=='ATR_control' else cfg['sl'];sim=simulate(r,bars,tp,sl)
                if r['close_reason'] not in ['TAKE_PROFIT','STOP_LOSS']:sim['split']='excluded_external_close'
                elif not sim['entry_bar_consistent']:sim['split']='excluded_entry_bar_inconsistency'
                elif not sim['complete_horizon']:sim['split']='excluded_incomplete_24h'
                elif r['entry_ms']+24*3600000<=cut:sim['split']='train'
                elif r['entry_ms']>=cut:sim['split']='test'
                else:sim['split']='purged_train_boundary'
                sim['symbol']=symbol;sim['config_id']=cfg['id'];variants[cfg['id']].append(sim);records.append(sim)
            for split in ['train','test','purged_train_boundary','excluded_incomplete_24h']:
                s=[r for r in variants[cfg['id']] if r['split']==split];allgrids.append({'symbol':symbol,'config':cfg,'split':split,**summary(s)})
        baseline=variants['pair_1_1'];trainbase=[r for r in baseline if r['split']=='train'];testbase=[r for r in baseline if r['split']=='test'];scores=[]
        for cfg in [c for c in configs if c['family']=='individual']:
            neighbors=[c for c in configs if c['family']=='individual' and abs(c['i']-cfg['i'])+abs(c['j']-cfg['j'])<=1];means=[summary([r for r in variants[c['id']] if r['split']=='train'])['mean_lower'] for c in neighbors]
            if means and all(x is not None for x in means):scores.append((float(np.mean(means)),cfg,neighbors))
        best=max(scores,key=lambda a:a[0]) if scores else None
        candidate=best[1] if best else None;testchosen=[r for r in variants[candidate['id']] if r['split']=='test'] if candidate else [];trainchosen=[r for r in variants[candidate['id']] if r['split']=='train'] if candidate else []
        delta=[];baseids={r['id']:r for r in testbase}
        for r in testchosen:
            b=baseids[r['id']];delta.append({'close_day_utc':r['entry_day_utc'],'net_usdt':r['lower_net']-b['upper_net']})
        ci=block_ci(delta,block=1) if delta else None;enough=len(trainbase)>=30 and len(testbase)>=15 and len({r['entry_day_utc'] for r in trainbase})>=3 and len({r['entry_day_utc'] for r in testbase})>=2
        neighborhood=[{'tp':c['tp'],'sl':c['sl'],'test':summary([r for r in variants[c['id']] if r['split']=='test'])} for c in best[2]] if best else []
        robust=bool(enough and ci and ci['mean_per_trade_95'][0]>0 and all(n['test']['lower_net']>summary(testbase)['lower_net'] for n in neighborhood) and summary(testchosen)['censored_share']<=.05 and summary(testchosen)['ambiguous_share']<=.1)
        # Changed exits can collide with later recorded entries. This audit
        # cannot supply missing alternative signals after slots are freed.
        conflicts=[]
        if candidate:
            for r in variants[candidate['id']]:
                nxt=next((x for x in rr if x['entry_ms']>r['entry_ms']),None)
                if nxt and (r['latest_exit_bar_end_ms'] is None or r['latest_exit_bar_end_ms']>nxt['entry_ms']):conflicts.append(r['id'])
        if conflicts:robust=False
        six=[]
        if candidate:
            for cfg in [next(c for c in configs if c['id']=='pair_1_1'),candidate]:
                zz=[]
                for r in rr:
                    s=simulate(r,bars,cfg['tp'],cfg['sl'],hours=6)
                    if s['complete_horizon'] and r['entry_ms']>=cut and r['close_reason'] in ['TAKE_PROFIT','STOP_LOSS']:zz.append(s)
                six.append({'config':cfg,**summary(zz)})
        proposals.append({'symbol':symbol,'n_all_closed':len(rr),'current_TP':baseTP,'current_SL':baseSL,'train':summary(trainbase),'test':summary(testbase),'sufficient_counts_gate':enough,'training_neighborhood_candidate':candidate if enough else None,'exploratory_center_not_a_recommendation':candidate if best else None,'candidate_train':summary(trainchosen),'candidate_test':summary(testchosen),'test_delta_lower_ci':ci,'neighborhood':neighborhood if enough else [],'new_exit_possible_conflict_ids':conflicts,'six_hour_sensitivity':six,'recommendation':'prospective shadow range only; no production change' if robust else 'не установлены; действующие TP/SL не менять по этому исследованию','robust_proposal_gate':robust,'reason':'Insufficient independent days/trades, uncertain interval/ordering, or conditional-entry scheduling limitation; no exact optimal values claimed'})
        print(symbol,'train/test',len(trainbase),len(testbase),'center',candidate,'robust',robust,flush=True)
    save('tp_sl_optimization.json',{'protocol':read('protocol.json')['tp_sl_primary'],'split_at_utc':iso(cut),'grid':allgrids,'by_pair':proposals,'warning':'Fixed observed entry cohort. Intrabar threshold-fill ranges are conditional on candle paths and do not bound exchange execution/funding. No full signal or portfolio backtest.'});save('tp_sl_replay_records.json.gz',records)


if __name__=='__main__':main()

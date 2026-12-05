from experiment import *
from audit_trades import audit_frame
from study import ms


def main():
    all_rows=[];wall=[];native=[];survivors=[]
    audit=read('trade_audit.json')
    for symbol in PAIRS:
        f=load(symbol);ev=read(f'events_{symbol}.json.gz');native.append(read(f'native_{symbol}.json'));raw=swing_candidates(f)
        survivors.append({'symbol':symbol,'left3_candidates':len(raw),'survive3':sum(r['survived'] for r in raw),'survive3_positive_reaction':sum(r['survived'] and r['reaction_bps']>0 for r in raw)})
        for model in 'ABCD':
            g=[r for r in ev if r['model']==model];reactions=[r['side']*(float(f.close.iloc[r['available']])-r['price'])/r['price']*10000/r['unit'] for r in g]
            all_rows.append({'symbol':symbol,'model':model,'confirmed_including_right_censor':len(g),'mean_reaction_at_availability_frozen_units':np.mean(reactions),'median_delay_bars':np.median([r['available']-r['pivot'] for r in g]),'p90_delay_bars':np.quantile([r['available']-r['pivot'] for r in g],.9)})
        ff,_=audit_frame(symbol);rr=[r for r in audit['rows'] if r['symbol']==symbol and r['status']=='closed' and r.get('cluster_match')];dist=[]
        for r in rr:
            j=int(np.searchsorted(ff.end_ms.to_numpy(),ms(r['scenario']['created_at']),side='right')-1);dist.append(float(r['db']['wall_level_distance_bps'])/float(ff.ATR14.iloc[j]))
        wall.append({'symbol':symbol,'n':len(dist),'median_wall_distance_VU':np.median(dist) if dist else None,'q90_wall_distance_VU':np.quantile(dist,.9) if dist else None,'coverage_selected_old_deals':{str(k):np.mean(np.array(dist)<=k) if dist else None for k in [.1,.25,.5,.75]}})
    write('additional_metrics.json',{'availability':all_rows,'C_survival_counts':survivors,'wall_distance_selected_only':wall,'native':native})
    print('additional metrics saved')


if __name__=='__main__':main()

"""Portable tables, fee classification, risk and strict holdout slot checks."""
from collections import defaultdict
from pathlib import Path
import json,gzip,csv,math
import numpy as np
from optimize import summary,OUT
from passage import net
def load(n):return json.loads((OUT/n).read_text(encoding='utf-8'))
def main():
    d=load('results.json');rows=load('inputs/trades65.json');rows.sort(key=lambda r:r['open_ms']);models=json.loads(gzip.decompress((OUT/'selected_outcomes.json.gz').read_bytes()));models={k:{int(i):v for i,v in m.items()} for k,m in models.items()};scans=json.loads(gzip.decompress((OUT/'search_records.json.gz').read_bytes()));modelrows=[];risk={};holdgate={}
    for name,res in models.items():
        for fee in [4,7.2]:
            s=summary(rows,res,fee);modelrows.append({'model':name,'fee_roundtrip_bps':fee,'n':s['n'],'known':s['known'],'unknown':s['unknown'],'unambiguous_fraction':s['unambiguous_fraction'],'ambiguous':s['ambiguous'],**{side+'_'+key:value for side in ['lower','upper'] for key,value in s[side].items()}})
        hold=rows[43:];accepted=[];blocked=[];until={}
        for r in hold:
            if until.get(r['symbol'],0)>r['open_ms']:blocked.append(r['id']);continue
            accepted.append(r);until[r['symbol']]=res[r['id']]['latest_label_ms']
        holdgate[name]={'accepted_n':len(accepted),'blocked_ids':blocked,'fees':{str(f):summary(accepted,res,f) for f in [4,7.2]}}
        losses=[-net(r,res[r['id']]['sl_price'],4) for r in rows];tps=[abs(res[r['id']]['tp_price']-r['fill'])/r['atr_price'] for r in rows];sls=[abs(res[r['id']]['sl_price']-r['fill'])/r['atr_price'] for r in rows]
        risk[name]={'planned_loss_USDT_median_fee4':float(np.median(losses)),'planned_loss_USDT_max_fee4':max(losses),'TP_ATR_actual_range':[min(tps),max(tps)],'SL_ATR_actual_range':[min(sls),max(sls)],'nominal_1bp_per_side_cost':sum(r['notional']*.0002 for r in rows),'longer_than_original_Exit_n':sum(not res[r['id']]['unknown'] and res[r['id']]['latest_label_ms']>r['close_ms']+60000 for r in rows)}
    with (OUT/'model_comparison.csv').open('w',encoding='utf-8-sig',newline='') as f:w=csv.DictWriter(f,fieldnames=modelrows[0]);w.writeheader();w.writerows(modelrows)
    pairs=[];cohorts={}
    for fee in ['4','72']:
        common=d['global_fits'][fee]['full']['config'];shared=d['global_fits'][fee]['residual_pool_full']['config'];hybrid=models['HYBRID_JOINT_FULL_FEE'+fee]
        for r in d['pair_fits'][fee]:
            rr=[t for t in rows if t['symbol']==r['symbol']];cfg=r['full_fit']['config'] if r['full_fit'] else shared
            a={f:summary(rr,hybrid,f) for f in [4,7.2]}
            pairs.append({'fit_fee_bps':4 if fee=='4' else 7.2,'symbol':r['symbol'],'n':r['n'],'individual_fit':bool(r['full_fit']),'k_tp':cfg[0],'k_sl':cfg[1],'source':'individual same-sample fit' if r['full_fit'] else 'single shared residual-pool coefficient, not individual fit','actual_recorded_net':sum(x['profit_usdt'] for x in rr),'actual_repriced_net4':sum(net(x,x['exit'],4) for x in rr),'model_net4_lower':a[4]['lower']['net'],'model_net4_upper':a[4]['upper']['net'],'model_net72_lower':a[7.2]['lower']['net'],'model_net72_upper':a[7.2]['upper']['net'],'WR4':a[4]['lower']['WR'],'PF4':a[4]['lower']['PF'],'E4':a[4]['lower']['expectancy'],'DD4':a[4]['lower']['drawdown_case'],'known4':a[4]['known'],'unknown4':a[4]['unknown'],'status':r['status']})
    with (OUT/'pair_configuration.csv').open('w',encoding='utf-8-sig',newline='') as f:w=csv.DictWriter(f,fieldnames=pairs[0]);w.writeheader();w.writerows(pairs)
    # Compare identical cells once, not duplicate fee-specific fit runs.
    selected=[r for r in scans if r['scope']=='global_full_4' and not r['flat'] and r['mode']=='lower'];classes={}
    for scope in ['global_full_4']+[s+'_full_4' for s in sorted({r['symbol'] for r in rows}) if sum(x['symbol']==s for x in rows)>=3]:
        unique={(r['tp'],r['sl']):r for r in scans if r['scope']==scope and r['known']==r['n'] and not r['unknown'] and not r['flat'] and r['mode']=='lower'}
        both=[r for r in unique.values() if r['fee4_lower_net']>0 and r['fee7.2_lower_net']>0];low=[r for r in unique.values() if r['fee4_lower_net']>0 and r['fee7.2_lower_net']<=0]
        classes[scope]={'evaluated_unique_complete_cells':len(unique),'profitable_both_n':len(both),'profitable_only_fee4_n':len(low),'examples_only4':sorted(low,key=lambda r:r['fee4_lower_net'],reverse=True)[:3]}
    closes={s:{int(b[0])+60000:b[4] for b in json.loads(gzip.decompress((OUT/'candles'/(s+'_1m.json.gz')).read_bytes()))['candles']} for s in {r['symbol'] for r in rows}}
    mtm={};cutoff=int(__import__('datetime').datetime.fromisoformat(d['cutoff']).timestamp()*1000)
    for name in ['CURRENT_PUBLIC_FIRST_PASSAGE','GLOBAL_FULL_FEE4','HYBRID_JOINT_FULL_FEE4','HYBRID_JOINT_FORWARD_FEE4']:
        res=models[name];mtm[name]={}
        for fee in [4,7.2]:
            tag='f4' if fee==4 else 'f72';peak=dd=0
            for t in range(min(r['open_ms'] for r in rows)//60000*60000+60000,cutoff+1,60000):
                equity=0
                for r in rows:
                    if r['open_ms']>t:continue
                    z=res[r['id']]
                    if not z['unknown'] and z['latest_label_ms']<=t:equity+=z[tag+'_lower']
                    else:
                        price=closes[r['symbol']].get(t)
                        if price is not None:equity+=net(r,price,fee)
                peak=max(peak,equity);dd=max(dd,peak-equity)
            mtm[name][str(fee)]={'sampled_1m_liquidation_drawdown':dd,'terminal_including_unresolved_MTM':equity}
    result={'risk':risk,'minute_mark_to_market':mtm,'holdout_gate_start_flat':holdgate,'fee_profitability_classes':classes,'pair_csv_rows':pairs,'fee_convention':'Primary entry rate is half roundtrip bps on initial notional; exit rate is half on actual exit notional. Flat total fee separately reported.'};(OUT/'tables.json').write_text(json.dumps(result,ensure_ascii=False,indent=2),encoding='utf-8')
    print('model rows',len(modelrows),'pair rows',len(pairs))
if __name__=='__main__':main()

"""Descriptive conditional exit sensitivity by pre-entry regime; no retuning."""
from collections import defaultdict
from core import *
from optimize_exits import summary

def main():
    trades={r['id']:r for r in read('trades_enriched.json')['closed']};groups=defaultdict(list)
    for r in read('tp_sl_replay_records.json.gz'):
        if r['split'] not in ['train','test']:continue
        t=trades[r['id']]
        groups[(r['symbol'],r['config_id'],r['split'],t['regime'])].append(r)
    result=[{'symbol':s,'config_id':c,'split':p,'regime':reg,**summary(rr)} for (s,c,p,reg),rr in groups.items()]
    save('tp_sl_regime_slices.json',{'rows':result,'note':'Regime determined before original scenario (explicit PENDING fallback for legacy27). Descriptive small subgroups; same predeclared grids, no regime-dependent selection, no precise regime-specific TP/SL justified.'})
    print(len(result),'per-pair/config/split/regime rows')

if __name__=='__main__':main()

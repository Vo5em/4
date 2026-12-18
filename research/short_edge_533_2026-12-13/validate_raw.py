"""Independent original-CSV checks: barriers beyond48h and all window extrema."""
from common import *
from decimal import Decimal
import pandas as pd
import numpy as np
def main():
    rows=load('inputs.json');values=json.loads(gzip.decompress((OUT/'selected_outcomes.json.gz').read_bytes()));manifest=load('tape_manifest.json');good={(r['symbol'],r['day']) for r in manifest['series']};cases=[];moves=[]
    def covered(r,end):return all((r['symbol'],datetime.fromtimestamp(ds/1e6,timezone.utc).strftime('%Y-%m-%d')) in good for ds in range(open_us(r)//DAY_US*DAY_US,end//DAY_US*DAY_US+1,DAY_US))
    for symbol in sorted({r['symbol'] for r in rows}):
        for model in ['current','C','A']:
            candidates=[r for r in rows if r['symbol']==symbol and values[model][str(r['id'])].get('print_resolved') and covered(r,values[model][str(r['id'])]['latest_us'])]
            if not candidates:continue
            r=max(candidates,key=lambda r:values[model][str(r['id'])]['latest_us']-open_us(r)) if model=='A' else candidates[0]
            v=values[model][str(r['id'])];e=v['outcomes'][0];cases.append({'row':r,'model':model,'TP':v['tp_price'],'SL':v['sl_price'],'expected':e,'expected_us':e['event']['possible']['lo'],'actual':None})
        candidates=[r for r in rows if r['symbol']==symbol and covered(r,open_us(r)+120*60000000)]
        if candidates:moves.append({'row':candidates[0],'points':[]})
    tasks={}
    for c in cases:
        for ds in range(open_us(c['row'])//DAY_US*DAY_US,c['expected_us']//DAY_US*DAY_US+1,DAY_US):tasks.setdefault((c['row']['symbol'],ds),{'cases':[],'moves':[]})['cases'].append(c)
    for c in moves:
        for ds in range(open_us(c['row'])//DAY_US*DAY_US,(open_us(c['row'])+120*60000000)//DAY_US*DAY_US+1,DAY_US):tasks.setdefault((c['row']['symbol'],ds),{'cases':[],'moves':[]})['moves'].append(c)
    for (symbol,ds),group in sorted(tasks.items()):
        path=ROOT/'research/market_archive_cache'/(symbol+datetime.fromtimestamp(ds/1e6,timezone.utc).strftime('%Y-%m-%d')+'.csv.gz')
        for frame in pd.read_csv(path,usecols=['timestamp','price'],dtype={'timestamp':str,'price':float},chunksize=250000):
            ts=frame.timestamp.to_numpy();t=np.rint(ts.astype(float)*1e6).astype(np.int64);p=frame.price.to_numpy()
            for c in group['cases']:
                if c['actual'] is not None:continue
                r=c['row'];tp=p>=c['TP'] if r['side']=='long' else p<=c['TP'];sl=p<=c['SL'] if r['side']=='long' else p>=c['SL'];hit=np.flatnonzero((t>=open_us(r))&(t<=c['expected_us'])&(tp|sl))
                if len(hit):
                    i=int(hit[0]);c['actual']={'at_us':int(Decimal(ts[i])*1000000),'price':float(p[i]),'reason':'TP' if tp[i] else 'SL'}
            for c in group['moves']:
                start=open_us(c['row']);mask=(t>=start)&(t<start+120*60000000)
                if np.any(mask):c['points'].extend(zip(t[mask].tolist(),p[mask].tolist()))
            last=max([c['expected_us'] for c in group['cases']]+[open_us(c['row'])+120*60000000 for c in group['moves']])
            if int(t[-1])>last:break
        print('Raw',symbol,datetime.fromtimestamp(ds/1e6,timezone.utc).date(),flush=True)
    errors=[]
    for c in cases:
        a=c['actual'];e=c['expected']
        if a is None or a['reason']!=e['reason'] or a['at_us']!=c['expected_us'] or abs(a['price']-e['event']['possible']['print_price'])>1e-10:errors.append({'kind':'exit','case':c})
    excursions=pd.read_csv(OUT/'excursions.csv');features=pd.read_csv(OUT/'movement_trade_windows.csv');movement_checks=0
    for c in moves:
        r=c['row'];a=np.asarray(c['points']);direction=1 if r['side']=='long' else -1
        for window in [5,10,15,20,30,45,60,120]:
            observed=a[a[:,0]<open_us(r)+window*60000000];signed=(observed[:,1]-r['fill'])*direction/r['atr_price'];mfe=max(0,float(signed.max()));mae=max(0,float(-signed.min()));expected=excursions[(excursions.id==r['id'])&(excursions.window_minutes==window)].iloc[0]
            if not expected.mfe_exact or abs(mfe-expected.mfe_lower_ATR)>1e-10 or abs(mae-expected.mae_lower_ATR)>1e-10:errors.append({'kind':'excursion','id':r['id'],'window':window,'mfe':mfe,'mae':mae})
            hitF=np.flatnonzero(signed>=1-1e-12);hitA=np.flatnonzero(signed<=-1+1e-12)
            firstF=observed[hitF[0],0] if len(hitF) else float('inf');firstA=observed[hitA[0],0] if len(hitA) else float('inf');race='F' if firstF<firstA else 'A' if firstA<firstF else 'A;F' if firstF<float('inf') else 'NONE'
            exp=features[(features.id==r['id'])&(features.window_minutes==window)&(features.level_ATR==1)].iloc[0].race
            if race!=exp:errors.append({'kind':'race','id':r['id'],'window':window,'raw':race,'compressed':exp})
            movement_checks+=1
    receipt={'passed':not errors,'exit_cases':len(cases),'movement_windows_checked':movement_checks,'pairs':len(moves),'beyond48h_exit_cases':sum(c['expected_us']-open_us(c['row'])>48*3600000000 for c in cases),'errors':errors,'exit_checks':cases,'movement_ids':[c['row']['id'] for c in moves]}
    save('raw_validation.json',receipt);assert not errors,'Independent raw validation failed';print('PASS',len(cases),movement_checks)
if __name__=='__main__':main()

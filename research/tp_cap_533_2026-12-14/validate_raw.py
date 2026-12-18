"""Independent first-exit scans of original cached CSV; no downloads."""
from support import *
from decimal import Decimal
import pandas as pd
def main():
    rows=load('inputs.json');values=json.loads(gzip.decompress((OUT/'selected_outcomes.json.gz').read_bytes()));good={(r['symbol'],r['day']) for r in read(SOURCE/'tape_manifest.json')['series']};cases=[]
    def covered(r,end):return all((r['symbol'],datetime.fromtimestamp(ds/1e6,timezone.utc).strftime('%Y-%m-%d')) in good for ds in range(open_us(r)//DAY_US*DAY_US,end//DAY_US*DAY_US+1,DAY_US))
    for symbol in sorted({r['symbol'] for r in rows}):
        for model in ['dynamic_100','fixed_100','dynamic_25']:
            candidates=[r for r in rows if r['symbol']==symbol and values[model][str(r['id'])].get('print_resolved') and covered(r,values[model][str(r['id'])]['latest_us'])]
            if not candidates:continue
            r=max(candidates,key=lambda r:(values[model][str(r['id'])]['outcomes'][0]['reason']=='TP',values[model][str(r['id'])]['cap_geometry']['binding']))
            v=values[model][str(r['id'])];e=v['outcomes'][0];cases.append({'row':r,'model':model,'TP':v['tp_price'],'SL':v['sl_price'],'expected':e,'expected_us':e['event']['possible']['lo'],'actual':None,'cap_geometry':v['cap_geometry']})
    tasks={}
    for c in cases:
        for ds in range(open_us(c['row'])//DAY_US*DAY_US,c['expected_us']//DAY_US*DAY_US+1,DAY_US):tasks.setdefault((c['row']['symbol'],ds),[]).append(c)
    for (symbol,ds),group in sorted(tasks.items()):
        raw=ROOT/'research/market_archive_cache'/(symbol+datetime.fromtimestamp(ds/1e6,timezone.utc).strftime('%Y-%m-%d')+'.csv.gz')
        for frame in pd.read_csv(raw,usecols=['timestamp','price'],dtype={'timestamp':str,'price':float},chunksize=250000):
            ts=frame.timestamp.to_numpy();t=np.rint(ts.astype(float)*1e6).astype(np.int64);p=frame.price.to_numpy()
            for c in group:
                if c['actual'] is not None:continue
                r=c['row'];tp=p>=c['TP'] if r['side']=='long' else p<=c['TP'];sl=p<=c['SL'] if r['side']=='long' else p>=c['SL'];hits=np.flatnonzero((t>=open_us(r))&(t<=c['expected_us'])&(tp|sl))
                if len(hits):
                    i=int(hits[0]);c['actual']={'at_us':int(Decimal(ts[i])*1000000),'price':float(p[i]),'reason':'TP' if tp[i] else 'SL'}
            if all(c['actual'] is not None for c in group) or int(t[-1])>max(c['expected_us'] for c in group):break
        print('Raw check',symbol,datetime.fromtimestamp(ds/1e6,timezone.utc).date(),flush=True)
    errors=[]
    for c in cases:
        a=c['actual'];e=c['expected']
        if a is None or a['reason']!=e['reason'] or a['at_us']!=c['expected_us'] or abs(a['price']-e['event']['possible']['print_price'])>1e-10:errors.append(c)
    save('raw_validation.json',{'passed':not errors,'n_cases':len(cases),'pairs':len({c['row']['symbol'] for c in cases}),'binding_cases':sum(c['cap_geometry']['binding'] for c in cases),'errors':errors,'cases':cases});assert not errors,'Raw replay differs';print('PASS',len(cases))
if __name__=='__main__':main()

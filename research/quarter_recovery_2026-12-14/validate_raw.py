from analyze import ROOT,PRIOR,OUT,a,read
from adapter import *
from analyze import OUT,read
def save(n,x):(OUT/n).write_text(json.dumps(x,ensure_ascii=False,indent=2),encoding="utf-8")
from decimal import Decimal
import pandas as pd
def main():
    rows=read('inputs.json');values={k:{int(i):v for i,v in z.items()} for k,z in json.loads(gzip.decompress((OUT/'selected_outcomes.json.gz').read_bytes())).items()}
    source=ROOT/'research/short_edge_533_2026-12-13';good={(x['symbol'],x['day']) for x in json.loads((source/'tape_manifest.json').read_text(encoding='utf-8-sig'))['series']};cases=[];DAY=86400000000
    def covered(r,end):return all((r['symbol'],datetime.fromtimestamp(ds/1e6,timezone.utc).strftime('%Y-%m-%d')) in good for ds in range(open_us(r)//DAY*DAY,end//DAY*DAY+1,DAY))
    for symbol in sorted({r['symbol'] for r in rows}):
        for model in ['balanced','late4','late2_balanced','all_positive']:
            if model!='balanced' and symbol not in ['BTCUSDT','OPUSDT']:continue
            candidates=[r for r in rows if r['symbol']==symbol and r['id'] in values[model] and values[model][r['id']].get('print_resolved') and covered(r,values[model][r['id']]['latest_us'])]
            if not candidates:continue
            r=max(candidates,key=lambda r:values[model][r['id']]['latest_us']-open_us(r));v=values[model][r['id']];cases.append({'model':model,'row':r,'TP':v['tp_price'],'SL':v['sl_price'],'expected':v['outcomes'][0],'expected_us':v['outcomes'][0]['event']['possible']['lo'],'actual':None})
    tasks={}
    for c in cases:
        for ds in range(open_us(c['row'])//DAY*DAY,c['expected_us']//DAY*DAY+1,DAY):tasks.setdefault((c['row']['symbol'],ds),[]).append(c)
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
        print('Raw',symbol,datetime.fromtimestamp(ds/1e6,timezone.utc).date(),flush=True)
    errors=[]
    for c in cases:
        a=c['actual'];e=c['expected']
        if a is None or a['at_us']!=c['expected_us'] or a['reason']!=e['reason'] or abs(a['price']-e['event']['possible']['print_price'])>1e-10:errors.append(c)
    save('raw_validation.json',{'passed':not errors,'n_cases':len(cases),'pairs':len({c['row']['symbol'] for c in cases}),'n_B_cases':sum(c['model']=='balanced' for c in cases),'errors':errors,'cases':cases});assert not errors;print('PASS',len(cases))
if __name__=='__main__':main()

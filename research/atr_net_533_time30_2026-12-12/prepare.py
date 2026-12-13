"""Freeze protocol and extract first deadline prints from verified local archives."""
from pathlib import Path
import sys,json,hashlib,gzip
from datetime import datetime,timezone
from concurrent.futures import ThreadPoolExecutor,as_completed
import numpy as np
import pandas as pd
OUT=Path(__file__).resolve().parent;OLD=OUT.parent/'atr_net_533_2026-12-12';ROOT=OUT.parents[1]
sys.path.insert(0,str(OLD))
from acquire_tapes import open_us,DAY_US
def read(p):return json.loads(p.read_text(encoding='utf-8-sig'))
def save(n,x):(OUT/n).write_text(json.dumps(x,ensure_ascii=False,indent=2),encoding='utf-8')
def job(meta,targets):
    raw=ROOT/meta['raw_path'];h=hashlib.sha256()
    with raw.open('rb') as f:
        for b in iter(lambda:f.read(2**20),b''):h.update(b)
    assert h.hexdigest()==meta['raw_sha256'],str(raw)
    pending=dict(targets);found={};count=0
    for frame in pd.read_csv(raw,usecols=['timestamp','price'],chunksize=250000):
        t=np.rint(frame.timestamp.to_numpy(dtype=float)*1e6).astype(np.int64);prices=frame.price.to_numpy(dtype=float);count+=len(t)
        for ident,deadline in list(pending.items()):
            i=int(np.searchsorted(t,deadline,'left'))
            if i<len(t):
                found[ident]={'price':float(prices[i]),'us':int(t[i]),'delay_seconds':(int(t[i])-deadline)/1e6,'source':'public_print','raw_path':meta['raw_path']};del pending[ident]
        if not pending:break
    return found,{'raw_path':meta['raw_path'],'sha256':h.hexdigest(),'rows_scanned':count,'found':len(found)}
def main():
    OUT.mkdir(exist_ok=True)
    for name in ['inputs.json','current_configuration.json']:
        source=OLD/name;(OUT/name).write_bytes(source.read_bytes())
    rows=read(OUT/'inputs.json');oldp=read(OLD/'protocol.json')
    protocol={'source':str(OLD),'cohort_n':533,'cohort_sha256':oldp['cohort_sha256'],'inputs_sha256':hashlib.sha256((OUT/'inputs.json').read_bytes()).hexdigest(),
      'price_cutoff_utc':oldp['price_cutoff_utc'],'horizon_seconds':1800,'fee_per_side_bps':3.6,'notional':750,'stake':30,'leverage':25,
      'coefficients':oldp['coefficients'],'refinement_multipliers':oldp['refinement_multipliers'],
      'full_search_anchors':'Current and previous48h winners are additional full-sample coarse anchors. Train-only search excludes these anchors.',
      'point_control':'Additional completeness diagnostic after uncertainty was identified; fit on the full sample, not an independent validation.',
      'full_objective':'Max SUM conservative Net envelope, all533 retained. Missing pre-deadline price chronology is explicitly unknown, with barrier/timeout bounds; never assigned a point outcome.',
      'robust_objective':'Max SUM conservative Net minus sum of three largest positive trade Nets per pair (or all positives if fewer than3). Full untrimmed Net also reported.',
      'risk_constrained':'Max SUM conservative Net with every tick-rounded SL loss including base fees <=30 USDT on fitting sample; not a liquidation model.',
      'validation':'70/30 chronological within pair, purge deadline execution >=first late Entry, train-only coefficients; historically reused periods, not fresh independent data.',
      'timeout':'Decide at Entry+1800s. First public print >=deadline, no price selection. Missing public prints: first available minute open >=deadline; explicit delay. No barrier decisions after deadline.',
      'missing_partial_minute':'Never use OHLC extremes after deadline. If last partial minute unobserved before timeout and no confirmed prior barrier, label unknown; bound possible exits by TP/SL/TIME without inventing which occurred.',
      'force_cost_sensitivity_bps':[0,1,2,5],'production_changes':False}
    save('protocol.json',protocol)
    manifest=read(OLD/'tape_manifest.json');good={(m['symbol'],m['day']):m for m in manifest['series'] if m.get('available')}
    tasks={};targets={r['id']:open_us(r)+1800000000 for r in rows}
    # Next UTC day is also searched if the deadline lies after the final print.
    for r in rows:
        deadline=targets[r['id']]
        for ds in [deadline//DAY_US*DAY_US,deadline//DAY_US*DAY_US+DAY_US]:
            day=datetime.fromtimestamp(ds/1e6,timezone.utc).strftime('%Y-%m-%d');key=(r['symbol'],day)
            if key in good:tasks.setdefault(key,[]).append((r['id'],deadline))
    found={};receipts=[]
    with ThreadPoolExecutor(max_workers=3) as pool:
        futures={pool.submit(job,good[key],ids):key for key,ids in tasks.items()}
        for f in as_completed(futures):
            values,receipt=f.result();receipts.append(receipt)
            for ident,v in values.items():
                if ident not in found or v['us']<found[ident]['us']:found[ident]=v
            print(len(receipts),'/',len(tasks),futures[f],flush=True)
    minutes={}
    for r in rows:
        ident=r['id'];deadline=targets[ident]
        # A later-day archive cannot leap over an unavailable current day.
        day=datetime.fromtimestamp(deadline/1e6,timezone.utc).strftime('%Y-%m-%d')
        if (r['symbol'],day) not in good:found.pop(ident,None)
        if ident not in found:
            if r['symbol'] not in minutes:minutes[r['symbol']]=np.asarray(read_gzip(OLD/'candles'/(r['symbol']+'_1m.json.gz'))['candles'])
            bars=minutes[r['symbol']];hit=bars[bars[:,0]*1000>=deadline]
            if len(hit):
                b=hit[0];found[ident]={'price':float(b[1]),'us':int(b[0])*1000,'delay_seconds':(int(b[0])*1000-deadline)/1e6,'source':'minute_open','raw_path':None}
        if ident in found:found[ident]['deadline_us']=deadline
    save('timeout_prices.json',found);save('timeout_archive_receipts.json',receipts)
    print('Timeout prices',len(found),'public',sum(v['source']=='public_print' for v in found.values()),flush=True)
def read_gzip(p):return json.loads(gzip.decompress(p.read_bytes()))
if __name__=='__main__':main()

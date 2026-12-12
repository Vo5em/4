"""Separate old fixed-bps cohort: no fitting, only locked model transfer."""
from concurrent.futures import ThreadPoolExecutor,as_completed
from pathlib import Path
from bisect import bisect_right
import json,gzip,requests,time,hashlib
from study import OUT,ROOT,load,save,ms,aggregate,actual
from prepare_features import rma
from replay import replay
def fetch(s):
    dest=OUT/'old_control_candles'/f'{s}_1m.json.gz'
    if dest.exists():return s
    oldpath=ROOT/f'research/signal_quality_2026-12-06/candles/{s}_1m.json.gz';old=json.loads(gzip.decompress(oldpath.read_bytes()))['candles'];new=json.loads(gzip.decompress((OUT/f'candles/{s}_1m.json.gz').read_bytes()))['candles']
    start=ms('2026-12-05T14:00:00+00:00');rows={r[0]:r for r in old+new if r[0]>=start};a=max(r[0] for r in old)+60000;b=min(r[0] for r in new);cursor=b-1
    while cursor>=a:
        for i in range(4):
            try:
                q=requests.get('https://api.bybit.com/v5/market/kline',params={'category':'linear','symbol':s,'interval':'1','limit':1000,'end':cursor},timeout=30);q.raise_for_status();d=q.json();assert d['retCode']==0;batch=d['result']['list'];break
            except Exception:
                if i==3:raise
                time.sleep(i+1)
        if not batch:raise ValueError('Empty old-control gap')
        for x in batch:
            t=int(x[0])
            if a<=t<b:rows[t]=[t,*map(float,x[1:7])]
        oldest=min(int(x[0]) for x in batch)
        if oldest>=cursor:raise ValueError('Pagination stalled')
        cursor=oldest-1
    rr=[rows[k] for k in sorted(rows)];assert all(v[0]-u[0]==60000 for u,v in zip(rr,rr[1:]))
    dest.write_bytes(gzip.compress(json.dumps({'candles':rr,'source':'public Bybit GET plus local caches','old_cache_sha256':hashlib.sha256(oldpath.read_bytes()).hexdigest()},separators=(',',':')).encode()));return s
def main():
    raw=load('inputs/previous_fixed_snapshot.json')['snapshot']['data']['virtual_trades'];raw=[r for r in raw if r['status']=='closed'];symbols=sorted({r['symbol'] for r in raw});(OUT/'old_control_candles').mkdir(exist_ok=True)
    with ThreadPoolExecutor(max_workers=4) as pool:
        for f in as_completed([pool.submit(fetch,s) for s in symbols]):print('old candles',f.result(),flush=True)
    candles={s:json.loads(gzip.decompress((OUT/f'old_control_candles/{s}_1m.json.gz').read_bytes()))['candles'] for s in symbols};five={};rr=[]
    for s in symbols:
        ff=json.loads(gzip.decompress((OUT/f'candles/{s}_5m.json.gz').read_bytes()))['candles'];five[s]=(ff,[r[0]+300000 for r in ff],rma(ff))
    for t in raw:
        m=t.get('strategy_metadata') or {};m=json.loads(m) if isinstance(m,str) else m;sc=m.get('scenario') or {};stamp=sc.get('created_at') or t['created_at'];ff,ends,atr=five[t['symbol']];i=bisect_right(ends,ms(stamp))-1
        r={k:t[k] for k in ['id','symbol','side']};r.update(open_ms=ms(t['opened_at']),close_ms=ms(t['closed_at']),fill=float(t['entry_fill_price'] or t['entry_price']),tp=float(t['take_profit']),sl=float(t['stop_loss']),atr_price=atr[i],tick=float(t['tick_size']),notional=float(t['position_notional_usdt']),rate=float(t['applied_fee_rate']),taker_rate=float(t['taker_fee_rate']),profit_usdt=float(t['profit_usdt']),gross_pnl_usdt=float(t['gross_pnl_usdt']),entry_fee=float(t['entry_fee_usdt']),exit_fee=float(t['exit_fee_usdt']),duration_minutes=(ms(t['closed_at'])-ms(t['opened_at']))/60000);rr.append(r)
    models=[{'name':'CURRENT'},{'name':'TP0.75_SL2','tp':.75,'sl':2},{'name':'TIME15','minutes':15},{'name':'TRAIL_075_05ATR','arm_ATR':.75,'trail_ATR':.5},{'name':'MIRROR_CURRENT'}];result={}
    cutoff=ms(load('study_summary.json')['data_cutoff'])
    for m in models:
        values={r['id']:replay(r,[b for b in candles[r['symbol']] if r['open_ms']<b[0]+60000<=min(cutoff,r['open_ms']+48*3600000)],m,min(cutoff,r['open_ms']+48*3600000)) for r in rr};result[m['name']]=aggregate(rr,values)
    save('old_control.json',{'n':len(rr),'actual':actual(rr),'models':result,'interpretation':'Different fixed-bps signals and market dates. Reconstructed closed-bar ATR at old scenario, not an original frozen ATR snapshot. External regime stress test only; never included in ATR fits.'});print(result)
if __name__=='__main__':main()

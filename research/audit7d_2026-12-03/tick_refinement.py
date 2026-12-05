"""Public trade-print first passage; fixed entries, not a bot ticker replay.

Daily archives are immutable local research inputs. gzip CRC is checked by
reading to EOF. Retain all price-change ticks in relevant 24h windows; removing
consecutive identical prices preserves first-passage times. No live DB access.
"""
import hashlib
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import timedelta
import requests
from core import *
from optimize_exits import levels,net_at,summary

DIR=OUT/'ticks';DIR.mkdir(exist_ok=True)
ARCHIVE_END=ms('2026-12-03T00:00:00+00:00')


def acquire(task):
    symbol,day,windows=task;name=f'{symbol}{day}'
    raw=DIR/f'{name}.csv.gz';cache=DIR/f'{name}.npz';meta=DIR/f'{name}.json'
    if cache.exists() and meta.exists():return json.loads(meta.read_text())
    url=f'https://public.bybit.com/trading/{symbol}/{name}.csv.gz'
    if not raw.exists():
        temp=DIR/f'{name}.part'
        for attempt in range(3):
            try:
                with requests.get(url,stream=True,timeout=(20,90)) as response:
                    response.raise_for_status()
                    with temp.open('wb') as out:
                        for b in response.iter_content(2**20):out.write(b)
                temp.replace(raw);break
            except Exception:
                if attempt==2:raise
    h=hashlib.sha256()
    with raw.open('rb') as f:
        for b in iter(lambda:f.read(2**20),b''):h.update(b)
    parts=[];count=0;last_stamp=-np.inf;first=None;last=None
    # pandas must consume the entire gzip stream, including its CRC/footer.
    for chunk in pd.read_csv(raw,usecols=['timestamp','price'],chunksize=250000):
        a=chunk[['timestamp','price']].to_numpy(dtype=float);a[:,0]*=1000
        if len(a):
            if a[0,0]<last_stamp or np.any(np.diff(a[:,0])<0):raise ValueError(f'Unordered {name}')
            first=float(a[0,0]) if first is None else first;last=float(a[-1,0]);last_stamp=last
        count+=len(a);mask=np.zeros(len(a),dtype=bool)
        for lo,hi in windows:mask|=(a[:,0]>=lo)&(a[:,0]<=hi)
        a=a[mask]
        if len(a):
            keep=np.r_[True,np.diff(a[:,1])!=0];a=a[keep]
            if parts and len(a) and parts[-1][-1,1]==a[0,1]:a=a[1:]
            if len(a):parts.append(a)
    ticks=np.concatenate(parts) if parts else np.empty((0,2))
    np.savez_compressed(cache,ticks=ticks)
    result={'symbol':symbol,'day':day,'url':url,'bytes':raw.stat().st_size,
        'sha256_gzip':h.hexdigest(),'gzip_crc_read_to_eof':True,'raw_rows':count,
        'first_ms':first,'last_ms':last,'retained_price_change_rows':len(ticks),
        'npz_sha256':hashlib.sha256(cache.read_bytes()).hexdigest()}
    meta.write_text(json.dumps(result),encoding='utf-8');return result


def download():
    rows=read('trades_enriched.json')['closed'];tasks=[]
    for symbol in PAIRS:
        windows=[(r['entry_ms'],min(r['entry_ms']+86400000,ARCHIVE_END)) for r in rows if r['symbol']==symbol and r['entry_ms']<ARCHIVE_END]
        days=sorted({datetime.fromtimestamp(t/1000,timezone.utc).strftime('%Y-%m-%d') for lo,hi in windows for t in range(int(lo//86400000)*86400000,int(hi//86400000)*86400000+1,86400000) if t<ARCHIVE_END})
        for day in days:
            start=ms(day+'T00:00:00+00:00');end=start+86400000
            ww=[(max(lo,start),min(hi,end)) for lo,hi in windows if lo<end and hi>=start]
            if ww:tasks.append((symbol,day,ww))
    results=[];errors=[]
    with ThreadPoolExecutor(max_workers=2) as pool:
        futures={pool.submit(acquire,t):t for t in tasks}
        for fut in as_completed(futures):
            t=futures[fut]
            try:
                r=fut.result();results.append(r);print(t[:2],r['raw_rows'],r['bytes'],flush=True)
            except Exception as e:errors.append({'symbol':t[0],'day':t[1],'error':repr(e)});print('ERROR',t[:2],repr(e),flush=True)
            save('tick_manifest.json',{'archive_cutoff_exclusive_utc':iso(ARCHIVE_END),'series':results,'errors':errors,'today_archive_status':404,'today_probe_utc':'2026-12-03','note':'No Dec3 daily archive at acquisition. Daily price changes retained only in original-entry 24h windows; no interpolation.'})


def first_passage(r,ticks,tp,sl,delay_ms=0):
    T,S=levels(r,tp,sl);end=min(r['entry_ms']+86400000,ARCHIVE_END)
    lo=np.searchsorted(ticks[:,0],r['entry_ms']+delay_ms,side='left')
    hi=np.searchsorted(ticks[:,0],end,side='right');a=ticks[lo:hi]
    direction=1 if r['side']=='long' else -1
    hit=(direction*(a[:,1]-T)>=-1e-12)|(direction*(a[:,1]-S)<=1e-12)
    ids=np.flatnonzero(hit)
    if len(ids):
        k=int(ids[0]);price=float(a[k,1]);at=float(a[k,0]);nets=[net_at(r,price)];stress=[net_at(r,price,3)];censored=False
    else:
        price=None;at=None;nets=[net_at(r,T),net_at(r,S)];stress=[net_at(r,T,3),net_at(r,S,3)];censored=True
    return {'id':r['id'],'symbol':r['symbol'],'entry_ms':r['entry_ms'],'entry_day_utc':iso(r['entry_ms'])[:10],
        'close_day_utc':r['close_day_utc'],'actual_net':r['net_usdt'],'lower_net':min(nets),'upper_net':max(nets),
        'lower_net_slip3':min(stress),'upper_net_slip3':max(stress),'ambiguous':censored,'right_censored':censored,
        'price':price,'first_passage_ms':at,'complete_horizon':r['entry_ms']+86400000<=ARCHIVE_END,'ticks_n':len(a)}


def analyze():
    primary=read('tp_sl_optimization.json');cut=ms(primary['split_at_utc']);rows=read('trades_enriched.json')['closed'];manifest=read('tick_manifest.json');by_pair=[];records=[];cal=[];cases=[]
    good={(m['symbol'],m['day']) for m in manifest['series']};bad=manifest['errors']
    for prop in primary['by_pair']:
        symbol=prop['symbol'];parts=[np.load(p)['ticks'] for p in sorted(DIR.glob(symbol+'20*.npz'))];ticks=np.concatenate(parts) if parts else np.empty((0,2))
        rr=[r for r in rows if r['symbol']==symbol and r['close_reason'] in ['TAKE_PROFIT','STOP_LOSS'] and r['entry_ms']<ARCHIVE_END]
        # Refuse to replay across missing daily archives.
        rr=[r for r in rr if all((symbol,datetime.fromtimestamp(d/1000,timezone.utc).strftime('%Y-%m-%d')) in good for d in range(int(r['entry_ms']//86400000)*86400000,int((min(r['entry_ms']+86400000,ARCHIVE_END)-1)//86400000)*86400000+1,86400000))]
        center=prop.get('exploratory_center_not_a_recommendation');variants=[('current',prop['current_TP'],prop['current_SL'],'individual')]
        if center:variants.append(('frozen_training_center',center['tp'],center['sl'],'individual'))
        cfgs={x['config']['id']:x['config'] for x in primary['grid'] if x['symbol']==symbol}
        variants.extend((name,c['tp'],c['sl'],c['family']) for name,c in cfgs.items())
        f=frame(symbol)
        summaries={};local={}
        for tag,tp,sl,family in variants:
            local[tag]=[]
            for r in rr:
                unit=float(f.ATR14.iloc[before(f,r['entry_ms'])]) if family=='ATR_control' else 1.
                z=first_passage(r,ticks,tp*unit,sl*unit);z['config']=tag;z['regime']=r['regime']
                z['split']='train' if r['entry_ms']+86400000<=cut else ('test' if r['entry_ms']>=cut else 'purged')
                local[tag].append(z);records.append(z)
                if tag=='current' and r['close_ms']<=ARCHIVE_END and not z['right_censored']:
                    cal.append({'id':r['id'],'net_difference':r['net_usdt']-z['lower_net'],'first_passage_minus_actual_exit_ms':z['first_passage_ms']-r['close_ms']})
                    if z['lower_net']*r['net_usdt']<0:
                        lo=np.searchsorted(ticks[:,0],z['first_passage_ms'])
                        direction=1 if r['side']=='long' else -1
                        # Several prints can share a timestamp; find the actual
                        # first SL print, not an earlier same-time price.
                        while lo<len(ticks) and direction*(ticks[lo,1]-r['sl_price'])>1e-12:lo+=1
                        hi=lo
                        while hi<len(ticks) and direction*(ticks[hi,1]-r['sl_price'])<=1e-12:hi+=1
                        cases.append({'id':r['id'],'symbol':symbol,'entry_utc':r['opened_at'],'stop':r['sl_price'],'first_print_utc':iso(z['first_passage_ms']),'price':z['price'],'first_beyond_stop_duration_ms':ticks[hi,0]-ticks[lo,0] if hi<len(ticks) else None,'price_change_ticks_first_excursion':hi-lo,'actual_exit_utc':r['closed_at'],'actual_net':r['net_usdt'],'first_print_replay_net':z['lower_net']})
            summaries[tag]={split:summary([z for z in local[tag] if z['split']==split]) for split in ['train','test','purged']}
        delta=[];baseids={z['id']:z for z in local['current']}
        for z in local.get('frozen_training_center',[]):
            if z['split']=='test':delta.append({'close_day_utc':z['entry_day_utc'],'net_usdt':z['lower_net']-baseids[z['id']]['upper_net']})
        by_pair.append({'symbol':symbol,'summaries':summaries,'paired_conservative_delta_ci':block_ci(delta,block=1),'no_new_recommendation':True})
        print('REPLAY',symbol,len(rr),flush=True)
    errors=[r['net_difference'] for r in cal]
    save('tick_replay_records.json.gz',records)
    save('print_vs_ticker_cases.json',cases)
    save('tick_refinement.json',{'by_pair':by_pair,'calibration':{'n':len(cal),'median_actual_minus_first_print_net':np.median(errors) if errors else None,'p90_absolute_difference_usdt':np.quantile(np.abs(errors),.9) if errors else None,'rows':cal},'archive_errors':bad,'warning':'First public trade print after stored client entry timestamp; fixed original entries and notional. Timestamp alignment, ticker sampling, queue/fills and alternative entry scheduling are not reproduced. Centers frozen before tick acquisition; no retuning. Dec3 archive unavailable, entries on Dec3 excluded here and retained in original as-of candle report. Missing exits remain intervals, no forced time exit.'})


if __name__=='__main__':
    download();analyze()

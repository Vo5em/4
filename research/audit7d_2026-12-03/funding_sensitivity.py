"""Published funding rates with explicitly approximate reference notionals."""
from concurrent.futures import ThreadPoolExecutor,as_completed
import requests,time
from core import *


def okx(symbol,start,end):
    inst=('PEPE' if symbol=='1000PEPEUSDT' else symbol.removesuffix('USDT'))+'-USDT-SWAP';path=OUT/f'OKX_funding_{symbol}.json'
    if path.exists():return read(path.name)
    try:
        response=requests.get('https://www.okx.com/api/v5/public/funding-rate-history',params={'instId':inst,'limit':'400'},timeout=25);response.raise_for_status();d=response.json()
        if str(d.get('code'))!='0':raise ValueError(str(d.get('code')))
        data=d.get('data',[]);rows=[x for x in data if start<=int(x['fundingTime'])<=end]
        if len(data)==400 and min(int(x['fundingTime']) for x in data)>start:raise ValueError('Additional pagination needed')
        result={'symbol':symbol,'instrument':inst,'source':'https://www.okx.com/api/v5/public/funding-rate-history','rows':rows,'retrieved_at':datetime.now(timezone.utc).isoformat(),'error':None}
    except Exception as exc:result={'symbol':symbol,'instrument':inst,'rows':[],'error':type(exc).__name__+': '+str(exc)}
    save(path.name,result);return result


def main():
    snap=snapshot();end=ms(snap['identity']['snapshot_at']);data=read('trades_enriched.json')['all_current'];rates={};results=[];byvenue={}
    with ThreadPoolExecutor(max_workers=4) as pool:
        for done in as_completed([pool.submit(okx,s,ms(RESET),end) for s in PAIRS]):
            d=done.result();rates[d['symbol']]=d;print('OKX',d['symbol'],len(d['rows']),d.get('error'),flush=True)
    for venue in ['Bybit','OKX']:
        exposure=[]
        for symbol in PAIRS:
            rr=read(f'funding_{symbol}.json')['rows'] if venue=='Bybit' else rates[symbol]['rows'];bars=np.array(candles(symbol,1))
            for x in rr:
                t=int(x['fundingRateTimestamp'] if venue=='Bybit' else x['fundingTime']);rate=float(x['fundingRate'] if venue=='Bybit' else x.get('realizedRate') or x['fundingRate'])
                for r in data:
                    if r['symbol']!=symbol or not r['entry_ms'] or not(r['entry_ms']<=t<(r['close_ms'] if r['close_ms'] else end)):continue
                    j=int(np.searchsorted(bars[:,0]+60000,t,side='right')-1);ref=float(bars[max(j,0),4]);value=r['notional_usdt']*ref/r['entry_fill'];signed_fee=value*rate*(1 if r['side']=='long' else -1)
                    exposure.append({'venue':venue,'id':r['id'],'symbol':symbol,'funding_ms':t,'rate_published':rate,'reference_notional_usdt_proxy':value,'funding_cost_proxy_usdt':signed_fee,'reference_price_source':'Bybit previous completed 1m last-trade close, NOT actual settlement mark or OKX fill','is_actual_virtual_fee':False})
        byvenue[venue]={'position_settlements':len(exposure),'estimated_total_cost':sum(r['funding_cost_proxy_usdt'] for r in exposure),'rows':exposure,'unavailable_instruments':[s for s in PAIRS if venue=='OKX' and rates[s].get('error')]}
    save('funding_sensitivity.json',{'venues':byvenue,'warning':'Virtual model did not charge funding. Published venue rates are real; amounts use approximate Bybit reference notionals and do not establish actual OKX/Bybit account settlements.'})
    print(json.dumps({v:{k:x for k,x in d.items() if k!='rows'} for v,d in byvenue.items()}),flush=True)


if __name__=='__main__':main()

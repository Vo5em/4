"""Additional ATR check using only complete verified1m->5m aggregations."""
from support import *
import bisect
def main():
    rows=load('inputs.json');checks=[];source=[]
    for symbol in sorted({r['symbol'] for r in rows}):
        path=ROOT/'research/atr_net_533_2026-12-12/candles'/(symbol+'_1m.json.gz');bars=json.loads(gzip.decompress(path.read_bytes()))['candles'];groups={}
        for b in bars:groups.setdefault(int(b[0])//300000*300000,[]).append(b)
        five={}
        for t,bb in groups.items():
            if len(bb)==5 and [int(b[0]) for b in bb]==[t+i*60000 for i in range(5)]:five[t]=(bb[0][1],max(b[2] for b in bb),min(b[3] for b in bb),bb[-1][4])
        starts=sorted(five);source.append({'symbol':symbol,'minute_file_sha256':sha(path),'complete_5m_bars':len(starts)})
        for r in rows:
            if r['symbol']!=symbol or r['atr_source']!='saved_scenario_frozen':continue
            endpoint=r['atr_candle_end'];when=int(datetime.fromisoformat(endpoint.replace('Z','+00:00')).timestamp()*1000) if isinstance(endpoint,str) else int(endpoint)
            end=bisect.bisect_right(starts,when-300000);window=starts[max(0,end-499):end];value=None
            if len(window)>=250 and window[-1]+300000==when and all(b-a==300000 for a,b in zip(window,window[1:])):
                previous=None;tr=[]
                for t in window:
                    o,h,l,c=five[t];tr.append(max(h-l,abs(h-previous),abs(l-previous)) if previous is not None else h-l);previous=c
                value=sum(tr[:14])/14
                for x in tr[14:]:value+=(x-value)/14
            checks.append({'id':r['id'],'symbol':symbol,'saved_ATR_price':r['atr_price'],'candle_end_ms':when,'reconstructed_from_complete_1m_price':value,'relative_difference_pct':(value/r['atr_price']-1)*100 if value is not None else None,
                'method':'RMA14_last499_complete5m_aggregated_from_verified1m','available_bars':len(window),'used_in_replay':False})
    csvsave('saved_ATR_minute_crosscheck.csv',checks);save('saved_ATR_minute_crosscheck.json',{'checks':checks,'sources':source,'n_saved':len(checks),'n_available':sum(r['relative_difference_pct'] is not None for r in checks),'max_abs_diff_pct':max((abs(r['relative_difference_pct']) for r in checks if r['relative_difference_pct'] is not None),default=None)})
    print('Saved ATR crosscheck from1m:',sum(r['relative_difference_pct'] is not None for r in checks),'/',len(checks))
if __name__=='__main__':main()

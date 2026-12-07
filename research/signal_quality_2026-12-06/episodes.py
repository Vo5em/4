"""Post-hoc shared-level episodes; distinct walls do not imply independence."""
from collections import defaultdict
from core import *
from analyze_quality import selected_metrics,export

def main():
    out=[];overlaps=[]
    for period,rows in [('old',read('old_enriched.json')),('new',read('trades_enriched.json')['closed'])]:
        groups=defaultdict(list)
        for r in rows:
            if r.get('point1_ms') is not None and r.get('level_price') is not None:
                groups[(r['symbol'],r['side'],float(r['level_price']))].append(r)
        for key,z in groups.items():
            z=sorted(z,key=lambda r:r['point1_ms']);bunch=[]
            for r in z+[None]:
                if bunch and (r is None or r['point1_ms']-bunch[0]['point1_ms']>60000):
                    if len(bunch)>1:out.append({'period':period,'symbol':key[0],'side':key[1],'level':float(key[2]),'ids':[x['id'] for x in bunch],'first_P1_utc':iso(bunch[0]['point1_ms']),**selected_metrics(bunch)})
                    bunch=[]
                if r is not None:bunch.append(r)
        for symbol in PAIRS:
            z=sorted([r for r in rows if r['symbol']==symbol],key=lambda r:dt(r['opened_at']))
            for a,b in zip(z,z[1:]):
                if dt(a['closed_at'])>dt(b['opened_at']):overlaps.append([period,symbol,a['id'],b['id']])
    source={r['id']:r for r in read('trades_enriched.json')['closed']};example=[]
    for ident in [71543,71545]:
        r=source[ident];example.append({k:r[k] for k in ['id','symbol','side','wall_price','level_price','point1_ms','point2_ms','opened_at','closed_at','net_usdt','p1_to_entry_seconds_exact']})
    result={'episodes':out,'same_pair_open_overlap':overlaps,'example':example,
            'definition':'Exploratory: same pair/direction/exact captured level, first P1 within60s of episode start. Known stage timestamps only. No cooldown/new filter selected or tested.',
            'warning':'Multiple independent wall IDs can share one market episode. A common-level gate changes later signal availability; retained-entry selection is not a full replay.'}
    save('episodes.json',result);export('episode_examples.csv',example)
    print([(r['period'],r['ids'],r['net_usdt']) for r in out if r['period']=='new'],flush=True)

if __name__=='__main__':main()

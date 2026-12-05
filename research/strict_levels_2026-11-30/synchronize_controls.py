"""Keep duplicate treated metadata in matched files consistent with final events."""
from concurrent.futures import ProcessPoolExecutor
from experiment import *


def sync(symbol):
    events=read(f'events_{symbol}.json.gz');lookup={(e['model'],e['price'],e['available'],tuple(e['source_pivots'])):e for e in events};matched=read(f'controls_{symbol}.json.gz')
    for r in matched:
        e=r['treated'];new=lookup[(e['model'],e['price'],e['available'],tuple(e['source_pivots']))]
        for k in ['bounce1VU','touch_followup_complete','return4h','break4h','false_break4h']:assert e[k]==new[k]
        r['treated']=new
    write(f'controls_{symbol}.json.gz',matched);return symbol


if __name__=='__main__':
    with ProcessPoolExecutor(max_workers=4) as pool:
        for s in pool.map(sync,PAIRS):print('synced',s,flush=True)

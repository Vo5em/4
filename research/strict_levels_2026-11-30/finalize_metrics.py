"""Finalize formation context and count retests only before terminal break."""
from concurrent.futures import ProcessPoolExecutor
from compare import *


def finish(symbol):
    f=load(symbol);events=read(f'events_{symbol}.json.gz');updated={}
    for e in events:
        p=e['pivot'];j=e['available'];e['incoming_ER48']=float(f.ER48.iloc[p-1]);e['incoming_direction']=float(f.direction48.iloc[p-1]);e['formation_reaction_ATR14']=float(e['side']*(f.close.iloc[p+3]-e['price'])/e['price']*10000/f.ATR14.iloc[p-1]) if p+3<=j else None
        e['independent_retests_7d']=retests(e,f);updated[(e['model'],e['price'],j,tuple(e['source_pivots']))]=e
    write(f'events_{symbol}.json.gz',events)
    d=read(f'comparison_{symbol}.json');d['summary']=[]
    for model in ['A','B','C','D']:
        for fold in ['train_28_60','wf_60_90','wf_90_120','all']:
            rr=[r for r in events if r['model']==model and (fold=='all' or r['split']==fold)]
            d['summary'].append({'symbol':symbol,'model':model,'split':fold,**metrics(rr)})
    write(f'comparison_{symbol}.json',d)
    return symbol


if __name__=='__main__':
    with ProcessPoolExecutor(max_workers=4) as pool:
        for r in pool.map(finish,PAIRS):print('finalized',r,flush=True)
    aggregate()

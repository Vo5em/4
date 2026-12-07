from pathlib import Path
import json,hashlib,csv
from decimal import Decimal
from collections import defaultdict,Counter
from datetime import datetime,timezone,timedelta
OUT=Path(__file__).resolve().parent;ROOT=OUT.parents[1]
def parse(v):return datetime.fromisoformat(v.replace('Z','+00:00')).astimezone(timezone.utc)
def save(n,d):(OUT/n).write_text(json.dumps(d,ensure_ascii=False,indent=2,default=str),encoding='utf-8')
def snapshots():
    paths=list(ROOT.glob('research/*/database_snapshot*.json'))+[ROOT/'research/reset_2026-12-05/backup_manifest.json',OUT/'current_snapshot.json']
    paths+=list((ROOT/'research/reset_2026-11-26').glob('*.json'))
    for path in sorted(set(paths)):
        d=json.loads(path.read_text(encoding='utf-8-sig'))
        candidates=[d]
        for key in ['snapshot','before','after','data']:
            if isinstance(d.get(key),dict):candidates.append(d[key])
        for x in candidates:
            if isinstance(x.get('data'),dict):x=x['data']
            if isinstance(x.get('virtual_trades'),list):
                yield path,d,x;break
    path=Path('C:/Users/Egor/Downloads/virtual_trades.csv')
    if path.exists():
        rr=list(csv.DictReader(path.open(encoding='utf-8-sig',newline='')))
        for r in rr:
            for k,v in list(r.items()):
                if not v or v.upper()=='NULL':r[k]=None
            r['id']=int(r['id'])
        yield path,{'source_kind':'user_csv'}, {'virtual_trades':rr}
def main():
    union={};sources=[];conflicts=[]
    for path,d,x in snapshots():
        rr=x['virtual_trades'];src=str(path.relative_to(ROOT)) if path.is_relative_to(ROOT) else str(path);sources.append({'path':src,'sha256':hashlib.sha256(path.read_bytes()).hexdigest(),'rows':len(rr),'closed':sum(r.get('status')=='closed' for r in rr),'has_pairs':bool(x.get('trading_pairs')),'top_keys':list(d)})
        for r in rr:
            if r.get('status')!='closed' or not r.get('closed_at') or r.get('profit_usdt') is None:continue
            key=(r['id'],r.get('signal_id'))
            if key in union:
                prev=union[key]['trade']
                if prev['symbol']!=r['symbol'] or parse(prev['opened_at'])!=parse(r['opened_at']) or parse(prev['closed_at'])!=parse(r['closed_at']) or abs(Decimal(str(prev['profit_usdt']))-Decimal(str(r['profit_usdt'])))>Decimal('0.00000001'):conflicts.append({'key':key,'previous_source':union[key]['sources'].copy(),'source':src,'previous_net':prev['profit_usdt'],'net':r['profit_usdt']})
                union[key]['sources'].append(src)
            else:union[key]={'trade':r,'sources':[src]}
    rows=list(union.values());save('history_union.json',rows);save('history_sources.json',{'sources':sources,'conflicts':conflicts})
    days=[]
    for tz,offset in [('UTC',0),('Europe/Moscow',3)]:
        groups=defaultdict(list)
        for x in rows:groups[(parse(x['trade']['closed_at'])+timedelta(hours=offset)).date().isoformat()].append(x['trade'])
        for day,rr in groups.items():
            days.append({'timezone':tz,'day':day,'n':len(rr),'wins':sum(float(r['profit_usdt'])>0 for r in rr),'net':sum(float(r['profit_usdt']) for r in rr),'gross':sum(float(r.get('gross_pnl_usdt') or 0) for r in rr),'fees':sum(float(r.get('entry_fee_usdt') or 0)+float(r.get('exit_fee_usdt') or 0) for r in rr),'first_entry':min(r['opened_at'] for r in rr),'last_close':max(r['closed_at'] for r in rr),'pairs':dict(Counter(r['symbol'] for r in rr))})
    save('daily_pnl.json',days)
    print('sources',[(x['path'],x['closed']) for x in sources]);print('union',len(rows),'conflicts',len(conflicts));print('nearest160',json.dumps(sorted(days,key=lambda r:abs(r['net']-160))[:8],ensure_ascii=False))
if __name__=='__main__':main()

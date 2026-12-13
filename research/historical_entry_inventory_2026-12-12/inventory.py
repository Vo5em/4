"""Read local archives/records. pg_restore decodes to stdout; never connects to a DB."""
from pathlib import Path
import csv,collections,gzip,hashlib,io,json,re,subprocess,zipfile
from datetime import datetime,timezone

ROOT=Path(__file__).resolve().parents[2];OUT=Path(__file__).resolve().parent
EXCLUDE={'.git','.venv','analysis_env','pg_test_data','node_modules','__pycache__','test_postgres','market_archive_cache',OUT.name}
SOURCES=[];RECORDS=[];HASHES={}

def stamp(x):
    if not x:return None
    try:return datetime.fromisoformat(str(x).replace('Z','+00:00')).replace(tzinfo=timezone.utc) if datetime.fromisoformat(str(x).replace('Z','+00:00')).tzinfo is None else datetime.fromisoformat(str(x).replace('Z','+00:00')).astimezone(timezone.utc)
    except (ValueError,TypeError):return None

def normalized(row):
    row=dict(row)
    for k in ('strategy_metadata',):
        if isinstance(row.get(k),str):
            try:row[k]=json.loads(row[k])
            except (ValueError,TypeError):pass
    for k,v in list(row.items()):
        if v in ('','NULL','null','\\N'):row[k]=None
    return row

def add(row,source,locator):
    if not isinstance(row,dict) or not all(row.get(k) is not None for k in ('signal_id','symbol','status')):return
    if str(row['status']).lower() not in ('pending','open','closed','cancelled'):return
    if not row.get('created_at') and not row.get('opened_at'):return
    row=normalized(row);row['status']=str(row['status']).lower();row['symbol']=str(row['symbol']).upper()
    RECORDS.append({'row':row,'source':source,'locator':locator})

def walk(obj,source,loc=''):
    if isinstance(obj,dict):
        add(obj,source,loc)
        for k,v in obj.items():
            if isinstance(v,(dict,list)):walk(v,source,loc+'/'+str(k))
    elif isinstance(obj,list):
        for i,v in enumerate(obj):
            if isinstance(v,(dict,list)):walk(v,source,loc+'/'+str(i))

def process(raw,name,kind):
    sha=hashlib.sha256(raw).hexdigest();source={'id':len(SOURCES),'path':name,'bytes':len(raw),'sha256':sha,'kind':kind,'records':0}
    SOURCES.append(source)
    if sha in HASHES:
        source['identical_to_source']=HASHES[sha];return
    HASHES[sha]=source['id'];start=len(RECORDS)
    try:
        if kind=='csv':
            for i,row in enumerate(csv.DictReader(io.StringIO(raw.decode('utf-8-sig'))),2):add(row,source['id'],'line:'+str(i))
        else:walk(json.loads(raw.decode('utf-8-sig')),source['id'])
    except (ValueError,UnicodeError,csv.Error) as e:source['error']=str(e)
    source['records']=len(RECORDS)-start

def copy_unescape(value):
    if value==r'\N':return None
    table={'t':'\t','n':'\n','r':'\r','b':'\b','f':'\f','v':'\v','\\':'\\'}
    return re.sub(r'\\([0-7]{1,3}|.)',lambda m:chr(int(m[1],8)) if m[1].isdigit() else table.get(m[1],m[1]),value)

def dump(path):
    r=subprocess.run(['C:/Program Files/PostgreSQL/18/bin/pg_restore.exe','--data-only','--table=virtual_trades','--file=-',str(path)],capture_output=True,check=True)
    source={'id':len(SOURCES),'path':str(path.relative_to(ROOT)).replace('\\','/'),'kind':'pg_dump','bytes':path.stat().st_size,'sha256':hashlib.sha256(path.read_bytes()).hexdigest(),'records':0}
    decoded=OUT/'extracted_dumps'/(path.parent.name+'_virtual_trades.sql')
    decoded.parent.mkdir(exist_ok=True);decoded.write_bytes(r.stdout)
    source['decoded_file']=decoded.relative_to(OUT).as_posix()
    SOURCES.append(source);columns=None
    for i,line in enumerate(r.stdout.decode('utf-8').splitlines(),1):
        if line.startswith('COPY ') and 'virtual_trades (' in line:columns=line.split('(',1)[1].split(')',1)[0].split(', ')
        elif columns and line==r'\.':columns=None
        elif columns:
            fields=[copy_unescape(v) for v in line.split('\t')]
            if len(fields)!=len(columns):raise ValueError('COPY field count mismatch')
            add(dict(zip(columns,fields)),source['id'],'COPY-line:'+str(i));source['records']+=1

def files(root):
    for p in root.iterdir():
        if p.is_dir():
            if p.name not in EXCLUDE and not p.name.startswith('pg_'):yield from files(p)
        else:yield p

def score(item):
    row=item['row'];source=SOURCES[item['source']]
    return (row['status']=='closed',source['kind']=='pg_dump',bool(row.get('strategy_metadata')),
            len(row),str(row.get('closed_at')or''))

def main():
    all_files=list(files(ROOT/'backups'))+list(files(ROOT/'research'))+list(files(ROOT/'reports'))
    original=Path('C:/Users/Egor/Downloads/virtual_trades.csv')
    if original.exists():all_files.append(original)
    current=OUT/'current_readonly_snapshot.json'
    if current.exists():all_files.append(current)
    for p in all_files:
        name=p.relative_to(ROOT).as_posix() if p.is_relative_to(ROOT) else str(p)
        if p.suffix=='.dump':dump(p)
        elif p.suffix in ('.json','.csv'):
            raw=p.read_bytes()
            if b'signal_id' in raw and (b'opened_at' in raw or b'created_at' in raw):process(raw,name,p.suffix[1:])
        elif p.suffix=='.zip':
            with zipfile.ZipFile(p) as z:
                for n in z.namelist():
                    if n.endswith(('.json','.csv')) and any(word in n.lower() for word in ('snapshot','backup','trades','preflight','receipt')):
                        raw=z.read(n)
                        if b'signal_id' in raw and (b'opened_at' in raw or b'created_at' in raw):process(raw,name+'!/'+n,n.rsplit('.',1)[1])
    groups=collections.defaultdict(list)
    for item in RECORDS:
        row=item['row'];created=stamp(row.get('created_at'))
        key=(row['signal_id'],row['symbol'],created.isoformat() if created else '')
        groups[key].append(item)
    # CSVs without created_at can only join a uniquely identified signal.
    signal_groups=collections.defaultdict(list)
    for key in groups:
        if key[2]:signal_groups[key[:2]].append(key)
    for key in list(groups):
        if not key[2] and len(signal_groups[key[:2]])==1:groups[signal_groups[key[:2]][0]].extend(groups.pop(key))
    trades=[]
    for key,items in groups.items():
        items.sort(key=score,reverse=True);chosen=items[0];row=dict(chosen['row']);conflicts={}
        for field in ('opened_at','side','wall_id'):
            values=set(str(x['row'].get(field)) for x in items if x['row'].get(field))
            if field=='opened_at':values={stamp(v).isoformat() for v in values if stamp(v)}
            if len(values)>1:conflicts[field]=sorted(values)
        trades.append({'key':'|'.join(key),'row':row,'primary_source':chosen['source'],'primary_locator':chosen['locator'],
                       'origins':[{'source':x['source'],'locator':x['locator']} for x in items],'conflicts':conflicts})
    trades.sort(key=lambda t:(str(t['row'].get('opened_at')or t['row'].get('created_at')or''),str(t['row'].get('id'))))
    (OUT/'sources.json').write_text(json.dumps(SOURCES,ensure_ascii=False,indent=2),encoding='utf-8')
    (OUT/'unique_trades.json').write_text(json.dumps(trades,ensure_ascii=False),encoding='utf-8')
    summary={'sources':len(SOURCES),'source_rows':len(RECORDS),'unique':len(trades),'statuses':dict(collections.Counter(t['row']['status'] for t in trades)),
             'strategies':dict(collections.Counter(t['row'].get('strategy_id') or str(t['row']['signal_id']).split(':')[1] for t in trades)),
             'conflicts':sum(bool(t['conflicts']) for t in trades),'missing_created':sum(not t['row'].get('created_at') for t in trades)}
    (OUT/'inventory_summary.json').write_text(json.dumps(summary,indent=2),encoding='utf-8');print(json.dumps(summary,indent=2))

if __name__=='__main__':main()

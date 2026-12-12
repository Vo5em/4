"""Local transport, fresh baseline SQL preparation, and verified dump download."""
import argparse,base64,hashlib,json,re,subprocess
from pathlib import Path
from datetime import datetime,timezone
OUT=Path(__file__).resolve().parent;ROOT=OUT.parents[1]
SSH=['ssh','-i',str(Path.home()/'.ssh/codex_vpn'),'-o','BatchMode=yes','-o','StrictHostKeyChecking=yes','-o','ConnectTimeout=10','root@78.17.103.67']

def call(payload):
    code=(OUT/'remote_worker.py').read_text(encoding='utf-8')
    encoded=base64.b64encode(json.dumps(payload).encode()).decode()
    code+='\nimport base64\nasyncio.run(main(json.loads(base64.b64decode('+repr(encoded)+'))))\n'
    done=subprocess.run(SSH+['/root/4/.venv/bin/python -'],input=code,capture_output=True,text=True,encoding='utf-8',timeout=600)
    if done.returncode:raise RuntimeError('SSH phase failed: '+done.stderr[-1500:])
    return json.loads(done.stdout)

def write(name,data):(OUT/name).write_text(json.dumps(data,ensure_ascii=False,indent=2),encoding='utf-8')

def prepare(snapshot):
    old=(ROOT/'research/reset_2026-11-26/prepared_reset.sql').read_text(encoding='utf-8')
    pairs=sorted(snapshot['data']['trading_pairs'],key=lambda r:r['symbol'])
    configs=sorted(({k:v for k,v in r.items() if k not in {'strategy_state','updated_at'}} for r in snapshot['data']['pair_strategy_configs']),key=lambda r:r['symbol'])
    fields={'balance_usdt','initial_balance_usdt','engine_mode','initialized','cancelled_trade_count','last_cancelled_cleanup_at','last_cancelled_cleanup_deleted','updated_at'}
    runtime,=snapshot['data']['runtime_state'];glob={k:v for k,v in runtime.items() if k not in fields}
    for tag,obj in [('pairs',pairs),('config',configs),('global',glob)]:
        old,count=re.subn(r'\$'+tag+r'\$.*?\$'+tag+r'\$',lambda _: '$'+tag+'$'+json.dumps(obj,ensure_ascii=False)+'$'+tag+'$',old,flags=re.S)
        if count!=1:raise RuntimeError('Unexpected prepared SQL baseline')
    old=old.replace("-- SET LOCAL vnature.reset_approved = 'reset_virtual_1000_confirmed';","SET LOCAL vnature.reset_approved = 'reset_virtual_1000_confirmed';")
    sql=old[old.index('SET LOCAL lock_timeout'):]
    if not sql.rstrip().endswith('ROLLBACK;'):raise RuntimeError('Unexpected transaction terminator')
    sql=sql.rstrip()[:-len('ROLLBACK;')]
    (OUT/'approved_reset.sql').write_text('BEGIN;\nSET TRANSACTION READ WRITE;\n'+sql+'\nCOMMIT;\n',encoding='utf-8')
    write('settings_baseline.json',{'pairs':pairs,'strategy_configs':configs,'global_settings':glob})
    return sql

if __name__=='__main__':
    parser=argparse.ArgumentParser();parser.add_argument('phase',choices=['inspect','backup','prepare','apply']);args=parser.parse_args()
    if args.phase=='prepare':
        m=json.loads((OUT/'backup_manifest.json').read_text());prepare(m['snapshot']);print('Prepared current-baseline SQL; global settings unchanged')
    elif args.phase=='inspect':
        r=call({'phase':'inspect'});write('preflight.json',r)
        s=r['observations'][-1];print(json.dumps({'stable':r['stable'],'writers':s['writers'],'identity':s['identity'],'statistics':s['statistics'],'runtime':s['data']['runtime_state'],'pairs':len(s['data']['trading_pairs']),'sessions':s['sessions']},ensure_ascii=False))
    elif args.phase=='backup':
        pre=json.loads((OUT/'preflight.json').read_text())
        if not pre['stable'] or not all(s['writers']['stopped'] for s in pre['observations']):raise RuntimeError('No stopped stable preflight')
        r=call({'phase':'backup'});write('backup_manifest.json',r)
        dest=ROOT/'backups'/('cryptobase_reset_'+datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ'));dest.mkdir(parents=True,exist_ok=False)
        path=dest/'cryptobase.dump'
        command=['scp','-i',str(Path.home()/'.ssh/codex_vpn'),'-o','BatchMode=yes','-o','StrictHostKeyChecking=yes','root@78.17.103.67:'+r['remote_archive'],str(path)]
        subprocess.run(command,check=True,timeout=150)
        if hashlib.sha256(path.read_bytes()).hexdigest()!=r['sha256']:raise RuntimeError('Downloaded dump hash mismatch')
        write('backup_local_receipt.json',{'path':str(path),'bytes':path.stat().st_size,'sha256':r['sha256'],'download_hash_match':True})
        (dest/'manifest.json').write_text(json.dumps(r,ensure_ascii=False,indent=2),encoding='utf-8')
        print(json.dumps({'archive':str(path),'remote_archive':r['remote_archive'],'bytes':r['bytes'],'sha256':r['sha256'],'checks':[r['pg_dump_exit'],r['toc_exit'],r['decode_exit']]}))
    else:
        m=json.loads((OUT/'backup_manifest.json').read_text());local=json.loads((OUT/'backup_local_receipt.json').read_text())
        if hashlib.sha256(Path(local['path']).read_bytes()).hexdigest()!=m['sha256']:raise RuntimeError('Local backup mismatch')
        text=(OUT/'approved_reset.sql').read_text();sql=text.removeprefix('BEGIN;\nSET TRANSACTION READ WRITE;\n').removesuffix('\nCOMMIT;\n')
        r=call({'phase':'apply','sql':sql,'remote_archive':m['remote_archive'],'backup_sha256':m['sha256']});write('execution_receipt.json',r)
        if r.get('phase')!='verified_after_commit':raise RuntimeError('Reset did not finish safely: '+json.dumps({k:v for k,v in r.items() if k!='after'}))
        print(json.dumps({'phase':r['phase'],'committed':r['committed'],'statistics':r['after']['statistics'],'runtime':r['after']['data']['runtime_state'],'settings_unchanged':r['settings_unchanged'],'writers':r['writers']},ensure_ascii=False))

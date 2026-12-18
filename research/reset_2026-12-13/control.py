"""Approved clean reset transport. No bot start/deploy capability."""
import argparse,asyncio,base64,hashlib,json,subprocess
from pathlib import Path
OUT=Path(__file__).resolve().parent;ROOT=OUT.parents[1]
SSH=['ssh','-i',str(Path.home()/'.ssh/codex_vpn'),'-o','BatchMode=yes','-o','StrictHostKeyChecking=yes','-o','ConnectTimeout=10','root@78.17.103.67']
FILES=['script/false_breakout_atr_exits.json','script/atr_exits.py','script/trade_manager.py','script/engine.py']
def write(n,v):(OUT/n).write_text(json.dumps(v,ensure_ascii=False,indent=2),encoding='utf-8')
def call(payload):
    code=(ROOT/'research/reset_2026-12-08/remote_worker.py').read_text(encoding='utf-8').replace('approved_reset_20261208','approved_reset_20261213')
    encoded=base64.b64encode(json.dumps(payload).encode()).decode()
    code+='\nimport base64\nasyncio.run(main(json.loads(base64.b64decode('+repr(encoded)+'))))\n'
    p=subprocess.run(SSH+['/root/4/.venv/bin/python -'],input=code,capture_output=True,text=True,encoding='utf-8',timeout=600)
    if p.returncode:raise RuntimeError('SSH phase failed: '+p.stderr[-1200:])
    return json.loads(p.stdout)
def audit_code():
    code="""import pathlib,json,subprocess,hashlib
root=pathlib.Path('/root/4')
files=FILES
result={'service':subprocess.check_output(['systemctl','show','crypto-bot.service','-p','WorkingDirectory','-p','FragmentPath','-p','ActiveState','-p','MainPID'],text=True),'files':{}}
for n in files:
 p=root/n
 result['files'][n]={'sha256':hashlib.sha256(p.read_bytes()).hexdigest(),'normalized_sha256':hashlib.sha256(p.read_text().encode()).hexdigest()}
result['exit_configuration']=json.loads((root/files[0]).read_text())
print(json.dumps(result))
""".replace('FILES',repr(FILES))
    p=subprocess.run(SSH+['/root/4/.venv/bin/python -'],input=code,capture_output=True,text=True,encoding='utf-8',timeout=30)
    if p.returncode:raise RuntimeError('Read-only deployment audit failed: '+p.stderr[-600:])
    r=json.loads(p.stdout)
    for n,v in r['files'].items():v['matches_local']=v['normalized_sha256']==hashlib.sha256((ROOT/n).read_text(encoding='utf-8').encode()).hexdigest()
    write('deployment_readonly.json',r)
    return {'service':r['service'],'all4_match_local':all(v['matches_local'] for v in r['files'].values()),'holding_seconds':r['exit_configuration'].get('max_holding_seconds')}
def summary(s):
    states=s['data']['pair_strategy_configs'];keys={}
    for p in states:
        state=p['strategy_state'] or {};fb=state.get('false_breakout',{})
        keys[p['symbol']]={'root':list(state),'fb':list(fb),'scenarios':len(fb.get('scenarios',{}))}
    return {'identity':s['identity'],'statistics':s['statistics'],'runtime':s['data']['runtime_state'],'pairs':len(s['data']['trading_pairs']),'sessions':s['sessions'],'state_keys':keys,'writers':s.get('writers')}
def main():
    ap=argparse.ArgumentParser();ap.add_argument('phase',choices=['inspect','backup','prepare','apply','verify']);a=ap.parse_args()
    if a.phase=='inspect':
        r=call({'phase':'inspect'});write('preflight.json',r)
        print(json.dumps({'stable':r['stable'],'observation':summary(r['observations'][-1]),'deployment':audit_code()},ensure_ascii=False,default=str))
    elif a.phase=='backup':
        pre=json.loads((OUT/'preflight.json').read_text());assert pre['stable'] and all(s['writers']['stopped'] for s in pre['observations'])
        r=call({'phase':'backup'});write('backup_manifest.json',r)
        dest=ROOT/'backups'/Path(r['remote_archive']).parent.name.replace('reset_','cryptobase_reset_');dest.mkdir(parents=True,exist_ok=False)
        path=dest/'cryptobase.dump'
        subprocess.run(['scp',*SSH[1:-1],SSH[-1]+':'+r['remote_archive'],str(path)],check=True,timeout=180)
        assert path.stat().st_size==r['bytes'] and hashlib.sha256(path.read_bytes()).hexdigest()==r['sha256']
        receipt={'path':str(path),'bytes':r['bytes'],'sha256':r['sha256'],'download_hash_match':True}
        write('backup_local_receipt.json',receipt);(dest/'manifest.json').write_text(json.dumps(r,default=str,indent=2),encoding='utf-8')
        print(json.dumps({**receipt,'remote_archive':r['remote_archive'],'pg_dump_exit':r['pg_dump_exit'],'TOC_exit':r['toc_exit'],'decode_exit':r['decode_exit']}))
    elif a.phase=='prepare':
        text=(ROOT/'research/clean_start_2026-12-12/prepared_reset.sql').read_text(encoding='utf-8')
        assert text.rstrip().endswith('ROLLBACK;')
        text=text.replace("-- SET LOCAL bot.clean_reset_authorized = 'clean_virtual_1000';","SET LOCAL bot.clean_reset_authorized = 'clean_virtual_1000';")
        text=text.replace("-- SET LOCAL bot.clean_reset_database = 'cryptobase';","SET LOCAL bot.clean_reset_database = 'cryptobase';")
        (OUT/'approved_reset.sql').write_text(text.rstrip().removesuffix('ROLLBACK;')+'COMMIT;\n',encoding='utf-8')
        print('Prepared addressable reset; no schema, sequence, protected-data or start operations.')
    elif a.phase=='apply':
        m=json.loads((OUT/'backup_manifest.json').read_text());local=json.loads((OUT/'backup_local_receipt.json').read_text());rehearsal=json.loads((OUT/'restore_rehearsal.json').read_text())
        assert rehearsal['passed'] and rehearsal['sha256']==m['sha256'] and rehearsal['rollback_guard_preserved_data']
        assert hashlib.sha256(Path(local['path']).read_bytes()).hexdigest()==m['sha256']
        text=(OUT/'approved_reset.sql').read_text();assert text.rstrip().endswith('COMMIT;')
        body=text.replace('BEGIN;','',1).rstrip().removesuffix('COMMIT;')
        r=call({'phase':'apply','sql':body,'remote_archive':m['remote_archive'],'backup_sha256':m['sha256']});write('execution_receipt.json',r)
        if r.get('phase')!='verified_after_commit':raise RuntimeError('Reset failed: '+json.dumps({k:v for k,v in r.items() if k!='after'}))
        print(json.dumps({'phase':r['phase'],'committed':r['committed'],'settings_unchanged':r['settings_unchanged'],'observation':summary(r['after']),'writers':r['writers']},default=str))
    else:
        r=call({'phase':'inspect'});write('post_reset_verified.json',r)
        print(json.dumps({'stable':r['stable'],'observation':summary(r['observations'][-1])},default=str))
if __name__=='__main__':main()

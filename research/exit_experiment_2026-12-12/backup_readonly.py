"""Stream full pg_dump to local disk; no remote files/service/application writes."""
from pathlib import Path
from datetime import datetime,timezone
import subprocess,json,hashlib,os
OUT=Path(__file__).resolve().parent;ROOT=OUT.parents[1]
REMOTE=r'''
import asyncio,subprocess,sys,os,json,hashlib
from urllib.parse import urlsplit,unquote
from dotenv import dotenv_values
import asyncpg
async def main():
 url=dotenv_values('/root/4/.env')['DATABASE_URL'].replace('postgresql+asyncpg://','postgresql://',1);u=urlsplit(url)
 if unquote(u.path.lstrip('/'))!='cryptobase':raise RuntimeError('Wrong database')
 c=await asyncpg.connect(url,server_settings={'default_transaction_read_only':'on','application_name':'exit_experiment_backup_readonly','statement_timeout':'120000'})
 try:
  async with c.transaction(readonly=True,isolation='repeatable_read'):
   m={'identity':dict(await c.fetchrow("SELECT current_database() database,current_timestamp snapshot_at,current_setting('transaction_read_only') read_only")),'tables':{}}
   for table in ['virtual_trades','manual_plan_blocks','trading_pairs','pair_strategy_configs','runtime_state','market_prices','strategy_change_events']:
    docs=await c.fetch('SELECT to_jsonb(t)::text doc FROM public.'+table+' t ORDER BY doc');h=hashlib.sha256()
    for r in docs:b=r['doc'].encode();h.update(len(b).to_bytes(8,'big'));h.update(b)
    m['tables'][table]={'rows':len(docs),'all_columns_sha256':h.hexdigest()}
    if table!='virtual_trades':m[table]=[json.loads(r['doc']) for r in docs]
   m['trade_counts']=[dict(r) for r in await c.fetch('SELECT status,count(*) n FROM public.virtual_trades GROUP BY status')]
   m['active_trades']=[json.loads(r['doc']) for r in await c.fetch("SELECT to_jsonb(t)::text doc FROM public.virtual_trades t WHERE status IN ('open','pending') ORDER BY id")]
   m['trade_max_id']=await c.fetchval('SELECT max(id) FROM public.virtual_trades');snap=await c.fetchval('SELECT pg_export_snapshot()')
   env={**os.environ,'PGHOST':u.hostname or 'localhost','PGPORT':str(u.port or 5432),'PGUSER':unquote(u.username or ''),'PGPASSWORD':unquote(u.password or ''),'PGDATABASE':'cryptobase','PGCONNECT_TIMEOUT':'10','PGOPTIONS':'-c default_transaction_read_only=on -c lock_timeout=5000'}
   p=subprocess.Popen(['pg_dump','--format=custom','--create','--no-password','--snapshot='+snap],env=env,stdout=subprocess.PIPE,stderr=subprocess.PIPE);h=hashlib.sha256();size=0
   while True:
    b=p.stdout.read(1024*1024)
    if not b:break
    h.update(b);size+=len(b);sys.stdout.buffer.write(b)
   sys.stdout.buffer.flush();err=p.stderr.read();code=p.wait()
   if code:raise RuntimeError('pg_dump exit '+str(code))
   m.update(pg_dump_exit=code,bytes=size,sha256=h.hexdigest(),remote_files_written=False)
  m['service']=subprocess.run(['systemctl','show','crypto-bot.service','-p','MainPID','-p','ActiveState','-p','ExecMainStartTimestamp'],capture_output=True,text=True,check=True).stdout
  sys.stderr.write('BACKUP_MANIFEST='+json.dumps(m,default=str)+'\n')
 finally:await c.close()
asyncio.run(main())
'''
if __name__=='__main__':
 dest=ROOT/'backups'/('exit_experiment_'+datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ'));dest.mkdir(parents=True,exist_ok=False);partial=dest/'cryptobase.dump.partial'
 ssh=['ssh','-i',str(Path.home()/'.ssh/codex_vpn'),'-o','BatchMode=yes','-o','StrictHostKeyChecking=yes','root@78.17.103.67','/root/4/.venv/bin/python -']
 with partial.open('wb') as f:r=subprocess.run(ssh,input=REMOTE.encode(),stdout=f,stderr=subprocess.PIPE,timeout=300)
 if r.returncode:raise RuntimeError('Read-only backup failed: '+r.stderr.decode(errors='replace')[-1000:])
 line=next(x for x in r.stderr.decode().splitlines() if x.startswith('BACKUP_MANIFEST='));m=json.loads(line.split('=',1)[1]);assert m['identity']['read_only']=='on';assert hashlib.sha256(partial.read_bytes()).hexdigest()==m['sha256'];archive=partial.with_suffix('');partial.rename(archive)
 bin=Path('C:/Program Files/PostgreSQL/18/bin');toc=dest/'archive_toc.txt'
 with toc.open('wb') as f, (dest/'verification.log').open('wb') as log:
  listed=subprocess.run([str(bin/'pg_restore.exe'),'--list',str(archive)],stdout=f,stderr=log);decoded=subprocess.run([str(bin/'pg_restore.exe'),'--no-owner','--no-privileges','--file='+os.devnull,str(archive)],stdout=log,stderr=log)
 assert listed.returncode==decoded.returncode==0
 m.update(local_path=str(archive),TOC_exit=listed.returncode,decode_exit=decoded.returncode,local_SHA_matches=True,restore_tested=False)
 (OUT/'backup_manifest.json').write_text(json.dumps(m,ensure_ascii=False,indent=2),encoding='utf-8');(dest/'manifest.json').write_text(json.dumps(m,ensure_ascii=False,indent=2),encoding='utf-8');print(json.dumps({'path':str(archive),'bytes':m['bytes'],'sha256':m['sha256'],'counts':m['trade_counts'],'active':len(m['active_trades']),'service':m['service']}))

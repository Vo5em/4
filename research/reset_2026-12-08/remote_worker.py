"""Explicit reset phases. No application import, service control or deployment.

Transported over SSH stdin. Default controller phase is read-only inspection.
Apply uses the reviewed SQL, a final checked dump, and stopped-writer guards.
"""
import asyncio
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
from urllib.parse import urlsplit,unquote
import asyncpg
from dotenv import dotenv_values

TABLES=['manual_plan_blocks','market_prices','pair_strategy_configs','runtime_state',
        'strategy_change_events','trading_pairs','virtual_trades']


def writers():
    result=subprocess.run(['systemctl','show','crypto-bot.service','-p','ActiveState','-p','SubState',
                           '-p','MainPID','-p','Result','-p','ControlGroup'],capture_output=True,text=True,check=True)
    service=dict(line.split('=',1) for line in result.stdout.splitlines() if '=' in line)
    processes=[]
    for proc in Path('/proc').iterdir():
        if not proc.name.isdigit() or int(proc.name)==os.getpid():continue
        try:
            cwd=str((proc/'cwd').resolve());cmd=(proc/'cmdline').read_bytes().split(b'\x00')
            python=any(b'python' in x for x in cmd[:1])
            if cwd=='/root/4' and python:
                processes.append({'pid':int(proc.name),'program':Path(cmd[0].decode()).name})
        except (OSError,ValueError):continue
    cgroup_pids=[]
    if service.get('ControlGroup'):
        p=Path('/sys/fs/cgroup')/service['ControlGroup'].lstrip('/')/'cgroup.procs'
        if p.exists():cgroup_pids=p.read_text().split()
    stopped=(service.get('MainPID')=='0' and service.get('ActiveState') in {'inactive','failed'}
             and not processes and not cgroup_pids)
    return {'service':service,'application_processes':processes,'cgroup_pids':cgroup_pids,'stopped':stopped}


def require_stopped():
    state=writers()
    if not state['stopped']:raise RuntimeError('Application writer is not stopped')
    return state


def credentials():
    raw=dotenv_values('/root/4/.env')['DATABASE_URL'].replace('postgresql+asyncpg://','postgresql://',1)
    url=urlsplit(raw)
    if unquote(url.path.lstrip('/'))!='cryptobase':raise RuntimeError('Unexpected configured database')
    return raw,url


async def connect():
    raw,_=credentials()
    return await asyncpg.connect(raw,timeout=10,server_settings={
        'default_transaction_read_only':'on','application_name':'approved_reset_20261208',
        'statement_timeout':'120000','lock_timeout':'5000'})


async def snapshot(c):
    identity=dict(await c.fetchrow("SELECT current_database() AS database,current_timestamp AS at_utc,"
        "inet_server_addr()::text AS server_address,inet_server_port() AS server_port,"
        "current_setting('transaction_read_only') AS read_only,current_setting('server_version') AS version"))
    if identity['database']!='cryptobase':raise RuntimeError('Wrong database')
    tables=[r['tablename'] for r in await c.fetch("SELECT tablename FROM pg_tables WHERE schemaname='public' ORDER BY tablename")]
    if tables!=TABLES:raise RuntimeError('Unexpected public table inventory; re-audit required')
    data={};manifest={}
    for table in TABLES:
        docs=await c.fetch('SELECT to_jsonb(t)::text AS doc FROM public.'+table+' t ORDER BY doc')
        digest=hashlib.sha256()
        for r in docs:
            b=r['doc'].encode();digest.update(len(b).to_bytes(8,'big'));digest.update(b)
        manifest[table]={'rows':len(docs),'all_columns_sha256':digest.hexdigest()}
        data[table]=[json.loads(r['doc']) for r in docs]
    schema=[dict(r) for r in await c.fetch("SELECT * FROM information_schema.columns WHERE table_schema='public' ORDER BY table_name,ordinal_position")]
    sessions=[dict(r) for r in await c.fetch("SELECT pid,application_name,state,xact_start,backend_type FROM pg_stat_activity WHERE datname=current_database() AND pid<>pg_backend_pid() ORDER BY pid")]
    stats=dict(await c.fetchrow("SELECT count(*) AS total,count(*) FILTER(WHERE status='closed') AS closed,"
        "count(*) FILTER(WHERE status='open') AS open,count(*) FILTER(WHERE status='pending') AS pending,"
        "count(*) FILTER(WHERE status='cancelled') AS cancelled,coalesce(sum(profit_usdt),0) AS net_pnl,"
        "coalesce(sum(entry_fee_usdt),0) AS entry_fees,coalesce(sum(exit_fee_usdt),0) AS exit_fees,"
        "count(*) FILTER(WHERE status='closed' AND profit_usdt>0) AS wins,"
        "count(*) FILTER(WHERE status='closed' AND profit_usdt<0) AS losses FROM public.virtual_trades"))
    return {'identity':identity,'manifest':manifest,'data':data,'schema':schema,'sessions':sessions,'statistics':stats}


def equivalent_settings(before,after):
    if before['schema']!=after['schema']:raise RuntimeError('Schema changed')
    for table in ['trading_pairs','market_prices','strategy_change_events']:
        if before['manifest'][table]!=after['manifest'][table]:raise RuntimeError(table+' changed')
    old=sorted(before['data']['pair_strategy_configs'],key=lambda x:x['symbol'])
    new=sorted(after['data']['pair_strategy_configs'],key=lambda x:x['symbol'])
    if len(old)!=15 or len(new)!=15:raise RuntimeError('Expected 15 strategy configurations')
    for a,b in zip(old,new):
        if {k:v for k,v in a.items() if k!='strategy_state'}!={k:v for k,v in b.items() if k!='strategy_state'}:
            raise RuntimeError('Strategy settings changed')
        if b['strategy_state']!={}:raise RuntimeError('Scenario state not empty')
    fields={'balance_usdt','initial_balance_usdt','engine_mode','initialized','cancelled_trade_count',
            'last_cancelled_cleanup_at','last_cancelled_cleanup_deleted','updated_at'}
    a,=before['data']['runtime_state'];b,=after['data']['runtime_state']
    if {k:v for k,v in a.items() if k not in fields}!={k:v for k,v in b.items() if k not in fields}:
        raise RuntimeError('Global settings changed')
    if (b['balance_usdt']!=1000 or b['initial_balance_usdt']!=1000 or b['engine_mode']!='stopped'
        or b['cancelled_trade_count']!=0 or not b['initialized']):raise RuntimeError('Reset postconditions failed')
    if any(after['statistics'].values()) or after['manifest']['manual_plan_blocks']['rows']:
        raise RuntimeError('Residual trade data')


async def main(payload):
    phase=payload['phase'];c=await connect()
    try:
        if phase=='inspect':
            observed=[]
            for i in range(2):
                async with c.transaction(readonly=True,isolation='repeatable_read'):
                    s=await snapshot(c);s['writers']=writers();observed.append(s)
                if i==0:await asyncio.sleep(5)
            print(json.dumps({'phase':phase,'stable':observed[0]['manifest']==observed[1]['manifest'],
                              'observations':observed},default=str));return
        require_stopped()
        if phase=='backup':
            folder=Path('/root/cryptobase_backups')/('reset_'+datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S%fZ'))
            folder.mkdir(parents=True,exist_ok=False)
            if shutil.disk_usage(folder).free<100_000_000:raise RuntimeError('Insufficient backup disk space')
            partial=folder/'cryptobase.dump.partial';archive=folder/'cryptobase.dump'
            async with c.transaction(readonly=True,isolation='repeatable_read'):
                before=await snapshot(c);exported=await c.fetchval('SELECT pg_export_snapshot()')
                _,u=credentials()
                env={**os.environ,'PGHOST':u.hostname or 'localhost','PGPORT':str(u.port or 5432),
                     'PGUSER':unquote(u.username or ''),'PGPASSWORD':unquote(u.password or ''),
                     'PGDATABASE':'cryptobase','PGCONNECT_TIMEOUT':'10',
                     'PGOPTIONS':'-c default_transaction_read_only=on -c lock_timeout=5000'}
                with (folder/'pg_dump.log').open('wb') as log:
                    done=subprocess.run(['pg_dump','--format=custom','--create','--no-password',
                        '--snapshot='+exported,'--file='+str(partial)],env=env,stdout=log,stderr=log,timeout=300)
                if done.returncode or not partial.exists() or partial.stat().st_size==0:raise RuntimeError('pg_dump failed')
            with (folder/'archive_toc.txt').open('wb') as toc,(folder/'pg_restore_check.log').open('wb') as log:
                listed=subprocess.run(['pg_restore','--list',str(partial)],stdout=toc,stderr=log,timeout=120)
                decoded=subprocess.run(['pg_restore','--no-owner','--no-privileges','--file='+os.devnull,str(partial)],stdout=log,stderr=log,timeout=300)
            if listed.returncode or decoded.returncode:raise RuntimeError('Archive verification failed')
            partial.rename(archive)
            result={'phase':phase,'status':'verified_not_restore_tested','remote_archive':str(archive),
                    'bytes':archive.stat().st_size,'sha256':hashlib.sha256(archive.read_bytes()).hexdigest(),
                    'pg_dump_exit':done.returncode,'toc_exit':listed.returncode,'decode_exit':decoded.returncode,
                    'snapshot':before,'writers':require_stopped()}
            (folder/'manifest.json').write_text(json.dumps(result,default=str),encoding='utf-8')
            print(json.dumps(result,default=str));return
        if phase!='apply':raise RuntimeError('Unknown phase')
        archive=Path(payload['remote_archive'])
        archive.resolve().relative_to(Path('/root/cryptobase_backups').resolve())
        if hashlib.sha256(archive.read_bytes()).hexdigest()!=payload['backup_sha256']:raise RuntimeError('Backup hash mismatch')
        disk_manifest=json.loads((archive.parent/'manifest.json').read_text())
        if disk_manifest['status']!='verified_not_restore_tested':raise RuntimeError('Backup is not verified')
        sql=payload['sql'];receipt={'phase':'starting','committed':False,'backup_sha256':payload['backup_sha256']}
        try:
            async with c.transaction(isolation='repeatable_read'):
                await c.execute('SET TRANSACTION READ WRITE')
                await c.execute("SET LOCAL lock_timeout='5s'")
                await c.execute("SET LOCAL statement_timeout='60s'")
                await c.execute('LOCK TABLE '+','.join('public.'+t for t in TABLES)+' IN ACCESS EXCLUSIVE MODE')
                require_stopped();before=await snapshot(c)
                if before['manifest']!=disk_manifest['snapshot']['manifest']:raise RuntimeError('Data changed since final backup')
                await c.execute(sql)
                after=await snapshot(c);equivalent_settings(before,after)
                require_stopped();receipt.update(phase='committing',before_statistics=before['statistics'])
            receipt.update(committed=True,phase='readback')
            async with c.transaction(readonly=True,isolation='repeatable_read'):
                actual=await snapshot(c)
            equivalent_settings(before,actual)
            receipt.update(phase='verified_after_commit',after=actual,writers=writers(),settings_unchanged=True)
        except Exception as e:
            receipt.update(error_type=type(e).__name__,error=str(e))
        (archive.parent/'execution_receipt.json').write_text(json.dumps(receipt,default=str),encoding='utf-8')
        print(json.dumps(receipt,default=str))
    finally:await c.close()


"""Consistent read-only DB snapshot and read-only VPS provenance/journals."""
from pathlib import Path
from datetime import datetime,timezone
import subprocess,json,hashlib,gzip,base64
OUT=Path(__file__).resolve().parent;ROOT=OUT.parents[1]
REMOTE=r'''
import asyncio,json,hashlib,gzip,base64,subprocess
from pathlib import Path
from dotenv import dotenv_values
import asyncpg,trendln
async def main():
    url=dotenv_values('/root/4/.env')['DATABASE_URL'].replace('postgresql+asyncpg://','postgresql://')
    c=await asyncpg.connect(url,server_settings={'default_transaction_read_only':'on','statement_timeout':'120000','application_name':'seven_day_audit_readonly'})
    try:
        async with c.transaction(isolation='repeatable_read',readonly=True):
            out={'identity':dict(await c.fetchrow("SELECT current_database() AS database,current_timestamp AS snapshot_at,current_setting('transaction_read_only') AS read_only,current_setting('server_version') AS server_version,inet_server_addr()::text AS server_address,pg_postmaster_start_time() AS postgres_started"))}
            for name in ['virtual_trades','trading_pairs','pair_strategy_configs','runtime_state','strategy_change_events','market_prices','manual_plan_blocks']:
                out[name]=[dict(r) for r in await c.fetch('SELECT * FROM public.'+name)]
            out['schema']=[dict(r) for r in await c.fetch("SELECT table_name,column_name,data_type,is_nullable FROM information_schema.columns WHERE table_schema='public' ORDER BY table_name,ordinal_position")]
        root=Path('/root/4');out['vps_source_sha256']={str(p.relative_to(root)):hashlib.sha256(p.read_bytes()).hexdigest() for folder in ['script','database','app'] for p in (root/folder).glob('*.py')}
        out['vps_trendln_sha256']=hashlib.sha256(Path(trendln.__file__).read_bytes()).hexdigest()
        out['service']=subprocess.run(['systemctl','show','crypto-bot.service','-p','ActiveState','-p','MainPID','-p','ExecMainStartTimestamp','-p','WorkingDirectory'],capture_output=True,text=True).stdout
        out['journal_inventory']=[{'name':p.name,'bytes':p.stat().st_size} for p in (root/'logs').glob('*') if p.is_file()]
        journals={}
        for p in (root/'logs').glob('*'):
            if p.is_file() and ('scenario' in p.name or 'lifecycle' in p.name) and p.stat().st_size<20_000_000:
                journals[p.name]=base64.b64encode(gzip.compress(p.read_bytes())).decode()
        out['journals_gzip_base64']=journals
        print(json.dumps(out,default=str))
    finally:await c.close()
asyncio.run(main())
'''
if __name__=='__main__':
    result=subprocess.run(['ssh','-i',str(Path.home()/'.ssh/codex_vpn'),'-o','BatchMode=yes','-o','StrictHostKeyChecking=yes','root@78.17.103.67','/root/4/.venv/bin/python -'],input=REMOTE,capture_output=True,text=True,encoding='utf-8',timeout=150)
    if result.returncode:raise RuntimeError('Read-only audit capture failed: '+result.stderr[-1000:])
    data=json.loads(result.stdout);assert data['identity']['read_only']=='on'
    (OUT/'journals').mkdir(exist_ok=True)
    for name,value in data.pop('journals_gzip_base64').items():
        (OUT/'journals'/(name+'.gz')).write_bytes(base64.b64decode(value))
    data['local_source_sha256']={str(p.relative_to(ROOT)).replace('\\','/'):hashlib.sha256(p.read_bytes()).hexdigest() for folder in ['script','database','app'] for p in (ROOT/folder).glob('*.py')}
    data['semantic_source_differences']=[p for p,h in data['vps_source_sha256'].items() if hashlib.sha256((ROOT/p).read_bytes().replace(b'\r\n',b'\n')).hexdigest()!=h]
    path=OUT/('database_snapshot_'+datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ')+'.json');path.write_text(json.dumps(data,ensure_ascii=False,indent=2),encoding='utf-8')
    from collections import Counter
    print(json.dumps({'file':str(path),'identity':data['identity'],'status_counts':dict(Counter(r['status'] for r in data['virtual_trades'])),'service':data['service'],'semantic_source_differences':data['semantic_source_differences'],'journal_inventory':data['journal_inventory']}))

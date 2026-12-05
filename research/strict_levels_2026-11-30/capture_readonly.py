"""Read-only VPS audit via SSH; no imports of bot startup, no remote writes."""
import hashlib,json,subprocess
from pathlib import Path
from datetime import datetime,timezone
OUT=Path(__file__).resolve().parent;ROOT=OUT.parents[1]
REMOTE=r'''
import asyncio,json,hashlib
from pathlib import Path
from dotenv import dotenv_values
import asyncpg,trendln
async def main():
    url=dotenv_values('/root/4/.env')['DATABASE_URL'].replace('postgresql+asyncpg://','postgresql://')
    c=await asyncpg.connect(url,server_settings={'default_transaction_read_only':'on','statement_timeout':'120000','application_name':'strict_levels_readonly_research'})
    try:
        async with c.transaction(isolation='repeatable_read',readonly=True):
            out={'identity':dict(await c.fetchrow("SELECT current_database() AS database,current_timestamp AS snapshot_at,current_setting('transaction_read_only') AS read_only,current_setting('server_version') AS server_version"))}
            for name in ['virtual_trades','trading_pairs','pair_strategy_configs','runtime_state','strategy_change_events']:
                out[name]=[dict(r) for r in await c.fetch('SELECT * FROM public.'+name)]
        root=Path('/root/4')
        out['vps_source_sha256']={str(p.relative_to(root)):hashlib.sha256(p.read_bytes()).hexdigest() for folder in ['script','database'] for p in (root/folder).glob('*.py')}
        out['vps_trendln_sha256']=hashlib.sha256(Path(trendln.__file__).read_bytes()).hexdigest()
        print(json.dumps(out,default=str))
    finally:await c.close()
asyncio.run(main())
'''
if __name__=='__main__':
    run=subprocess.run(['ssh','-i',str(Path.home()/'.ssh/codex_vpn'),'-o','BatchMode=yes','-o','StrictHostKeyChecking=yes','root@78.17.103.67','/root/4/.venv/bin/python -'],input=REMOTE,text=True,capture_output=True,encoding='utf-8',timeout=150)
    if run.returncode:raise RuntimeError('Read-only remote capture failed: '+run.stderr[-1200:])
    data=json.loads(run.stdout)
    assert data['identity']['read_only']=='on'
    data['local_source_sha256']={str(p.relative_to(ROOT)).replace('\\','/'):hashlib.sha256(p.read_bytes()).hexdigest() for folder in ['script','database'] for p in (ROOT/folder).glob('*.py')}
    data['local_vps_source_differences']=[p for p,h in data['local_source_sha256'].items() if data['vps_source_sha256'].get(p)!=h]
    path=OUT/('database_snapshot_'+datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ')+'.json')
    path.write_text(json.dumps(data,ensure_ascii=False,indent=2),encoding='utf-8')
    from collections import Counter
    print(json.dumps({'file':str(path),'identity':data['identity'],'statuses':dict(Counter(r['status'] for r in data['virtual_trades'])),'local_vps_source_differences':data['local_vps_source_differences']}))

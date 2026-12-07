"""Read-only bounded database/source capture. No application startup."""
from pathlib import Path
import subprocess,json,hashlib
from datetime import datetime,timezone
OUT=Path(__file__).resolve().parent
REMOTE=r'''
import asyncio,json,hashlib,subprocess
from pathlib import Path
from dotenv import dotenv_values
import asyncpg
async def main():
    c=await asyncpg.connect(dotenv_values('/root/4/.env')['DATABASE_URL'].replace('postgresql+asyncpg://','postgresql://'),server_settings={'default_transaction_read_only':'on','statement_timeout':'60000','application_name':'atr_geometry_research_readonly'})
    try:
        async with c.transaction(isolation='repeatable_read',readonly=True):
            d={'identity':dict(await c.fetchrow("SELECT current_database() AS database, current_timestamp AS snapshot_at, current_setting('transaction_read_only') AS read_only, current_setting('server_version') AS server_version"))}
            for name in ['virtual_trades','trading_pairs','pair_strategy_configs','strategy_change_events','runtime_state','market_prices']:
                d[name]=[dict(r) for r in await c.fetch('SELECT * FROM public.'+name)]
        root=Path('/root/4');d['git_head']=subprocess.run(['git','-C',str(root),'rev-parse','HEAD'],capture_output=True,text=True).stdout.strip()
        d['source_sha256']={str(p.relative_to(root)):hashlib.sha256(p.read_bytes().replace(b'\r\n',b'\n')).hexdigest() for folder in ['script','database','app'] for p in (root/folder).glob('*.py')}
        print(json.dumps(d,default=str))
    finally:await c.close()
asyncio.run(main())
'''
if __name__=='__main__':
    p=subprocess.run(['ssh','-i',str(Path.home()/'.ssh/codex_vpn'),'-o','BatchMode=yes','-o','StrictHostKeyChecking=yes','root@78.17.103.67','/root/4/.venv/bin/python -'],input=REMOTE,capture_output=True,text=True,encoding='utf-8',timeout=90)
    if p.returncode:raise RuntimeError('Read-only capture failed: '+p.stderr[-1000:])
    d=json.loads(p.stdout);assert d['identity']['read_only']=='on'
    (OUT/'current_snapshot.json').write_text(json.dumps(d,ensure_ascii=False,indent=2),encoding='utf-8')
    print(json.dumps({'identity':d['identity'],'trades':len(d['virtual_trades']),'git_head':d['git_head'],'events':len(d['strategy_change_events'])}))

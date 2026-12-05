"""Read only PostgreSQL indexes and two nonsensitive retention settings."""
import subprocess,json
from pathlib import Path
OUT=Path(__file__).resolve().parent
REMOTE=r'''
import asyncio,json
from dotenv import dotenv_values
import asyncpg
async def main():
 d=dotenv_values('/root/4/.env');c=await asyncpg.connect(d['DATABASE_URL'].replace('postgresql+asyncpg://','postgresql://'),server_settings={'default_transaction_read_only':'on','application_name':'audit_operational_readonly'})
 try:
  async with c.transaction(readonly=True):
   out={'identity':dict(await c.fetchrow("SELECT current_database() AS database, current_timestamp AS observed_at,current_setting('transaction_read_only') AS read_only")),'virtual_trade_indexes':[dict(r) for r in await c.fetch("SELECT indexname,indexdef FROM pg_indexes WHERE schemaname='public' AND tablename='virtual_trades'")],'retention_env_overrides':{k:d.get(k) for k in ['CANCELLED_TRADE_RETENTION_MINUTES','CANCELLED_TRADE_CLEANUP_BATCH_SIZE']}}
  print(json.dumps(out,default=str))
 finally:await c.close()
asyncio.run(main())
'''
if __name__=='__main__':
 p=subprocess.run(['ssh','-i',str(Path.home()/'.ssh/codex_vpn'),'-o','BatchMode=yes','-o','StrictHostKeyChecking=yes','root@78.17.103.67','/root/4/.venv/bin/python -'],input=REMOTE,capture_output=True,text=True,encoding='utf-8',timeout=40)
 if p.returncode:raise RuntimeError('Read-only operational query failed')
 d=json.loads(p.stdout);assert d['identity']['read_only']=='on';(OUT/'operational_checks.json').write_text(json.dumps(d,ensure_ascii=False,indent=2),encoding='utf-8');print(json.dumps(d))

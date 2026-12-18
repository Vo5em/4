"""Restore final archive and rehearse reset ONLY in a new localhost *_test DB."""
import asyncio,hashlib,json,subprocess,sys,os
from pathlib import Path
from uuid import uuid4
import asyncpg
ROOT=Path(__file__).resolve().parents[2];OUT=Path(__file__).resolve().parent
BIN=Path('C:/Program Files/PostgreSQL/18/bin');DATA=(ROOT/'research/time30_update_2026-12-12/pg_data').resolve()
TABLES=['manual_plan_blocks','market_prices','pair_strategy_configs','runtime_state','strategy_change_events','trading_pairs','virtual_trades']
def command(args,name):
    with (OUT/name).open('wb') as f:p=subprocess.run(args,stdout=f,stderr=f,timeout=120,creationflags=subprocess.CREATE_NO_WINDOW,cwd=ROOT)
    if p.returncode:raise RuntimeError(name+': '+(OUT/name).read_text(errors='replace')[-1500:])
def canonical(rows):return sorted(json.dumps(r,sort_keys=True,ensure_ascii=False,separators=(',',':')) for r in rows)
def digest(rows):return hashlib.sha256('\n'.join(canonical(rows)).encode()).hexdigest()
async def snapshot(c):
    result={}
    for t in TABLES:result[t]=[json.loads(r['doc']) for r in await c.fetch('SELECT to_jsonb(t)::text doc FROM public.'+t+' t')]
    return result
async def run():
    local=json.loads((OUT/'backup_local_receipt.json').read_text());m=json.loads((OUT/'backup_manifest.json').read_text());archive=Path(local['path'])
    sha=hashlib.sha256(archive.read_bytes()).hexdigest();assert sha==m['sha256']==local['sha256']
    name='reset_20261213_'+uuid4().hex+'_test'
    c=await asyncpg.connect(host='127.0.0.1',port=65439,user='atr_test_admin',database='postgres')
    try:
        assert Path(await c.fetchval("SELECT current_setting('data_directory')")).resolve()==DATA
        await c.execute('CREATE DATABASE '+name)
    finally:await c.close()
    command([str(BIN/'pg_restore.exe'),'--exit-on-error','--no-owner','--no-privileges','-d','postgresql://atr_test_admin@127.0.0.1:65439/'+name,str(archive)],'restore.log')
    c=await asyncpg.connect(host='127.0.0.1',port=65439,user='atr_test_admin',database=name,server_settings={'TimeZone':'UTC'})
    try:
        before=await snapshot(c);expected=m['snapshot']['data'];checks={}
        for t in TABLES:
            same=canonical(before[t])==canonical(expected[t]);assert same,'Archive row mismatch: '+t
            checks[t]={'rows':len(before[t]),'canonical_sha256':digest(before[t]),'matches_production_snapshot':same}
        schema_before=[dict(r) for r in await c.fetch("SELECT * FROM information_schema.columns WHERE table_schema='public' ORDER BY table_name,ordinal_position")]
        deps=[dict(r) for r in await c.fetch("SELECT conname,conrelid::regclass::text table_name,pg_get_constraintdef(oid) definition FROM pg_constraint WHERE contype='f' AND confrelid IN ('public.virtual_trades'::regclass,'public.manual_plan_blocks'::regclass)")]
        body=(OUT/'approved_reset.sql').read_text().replace('BEGIN;','',1).rstrip().removesuffix('COMMIT;')
        body=body.replace("SET LOCAL bot.clean_reset_database = 'cryptobase';","SET LOCAL bot.clean_reset_database = '"+name+"';")
        guard=False
        try:
            async with c.transaction():
                await c.execute("UPDATE public.pair_strategy_configs SET strategy_state=(coalesce(strategy_state::jsonb,'{}'::jsonb)||'{\"atr_reference_do_not_erase\":1}'::jsonb)::json WHERE symbol='BTCUSDT'")
                await c.execute(body)
        except asyncpg.PostgresError as e:
            assert 'Unknown strategy-state keys' in str(e),str(e);guard=True
        assert guard and canonical((await snapshot(c))['pair_strategy_configs'])==canonical(before['pair_strategy_configs'])
        rolled_back=await snapshot(c)
        assert all(canonical(rolled_back[t])==canonical(before[t]) for t in TABLES)
        async with c.transaction():await c.execute(body)
        after=await snapshot(c)
        assert after['virtual_trades']==[] and after['manual_plan_blocks']==[]
        for t in ['trading_pairs','market_prices','strategy_change_events']:assert canonical(before[t])==canonical(after[t]),t
        stripped=lambda docs:canonical([{k:v for k,v in r.items() if k!='strategy_state'} for r in docs])
        assert stripped(before['pair_strategy_configs'])==stripped(after['pair_strategy_configs'])
        assert len(after['pair_strategy_configs'])==15 and all(r['strategy_state']=={} for r in after['pair_strategy_configs'])
        mutable={'balance_usdt','initial_balance_usdt','engine_mode','initialized','cancelled_trade_count','last_cancelled_cleanup_at','last_cancelled_cleanup_deleted','updated_at'}
        a,=before['runtime_state'];b,=after['runtime_state']
        assert {k:v for k,v in a.items() if k not in mutable}=={k:v for k,v in b.items() if k not in mutable}
        assert b['balance_usdt']==b['initial_balance_usdt']==1000 and b['engine_mode']=='stopped' and b['cancelled_trade_count']==0
        schema_after=[dict(r) for r in await c.fetch("SELECT * FROM information_schema.columns WHERE table_schema='public' ORDER BY table_name,ordinal_position")]
        assert schema_after==schema_before
        result={'passed':True,'sha256':sha,'restore_database':name,'endpoint':'127.0.0.1:65439','restore_exit':0,'archive_row_checks':checks,
            'foreign_keys':deps,'rollback_guard_preserved_data':guard,'schema_unchanged':True,'settings15_unchanged':True,
            'protected_tables_unchanged':True,'after_counts':{t:len(v) for t,v in after.items()},'runtime_after':b}
        (OUT/'restore_rehearsal.json').write_text(json.dumps(result,ensure_ascii=False,indent=2),encoding='utf-8')
        print(json.dumps({k:v for k,v in result.items() if k not in ['archive_row_checks','foreign_keys']},default=str))
    finally:await c.close()
def main():
    assert DATA.is_relative_to(ROOT/'research') and (DATA/'PG_VERSION').read_text().strip()=='18'
    started=False
    try:
        command([str(BIN/'pg_ctl.exe'),'-D',str(DATA),'-l',str(OUT/'local_postgres.log'),'-o','-p 65439 -h 127.0.0.1 -c max_connections=20','-w','-t','20','start'],'local_pg_start.log');started=True
        asyncio.run(run())
    finally:
        if started:command([str(BIN/'pg_ctl.exe'),'-D',str(DATA),'-m','fast','-w','stop'],'local_pg_stop.log')
if __name__=='__main__':main()

"""Restore only into a NEW isolated localhost database; compare every table."""
import asyncio
import hashlib
import json
from pathlib import Path
import subprocess
import sys
import asyncpg

OUT=Path(__file__).resolve().parent
BIN=Path('C:/Program Files/PostgreSQL/18/bin')
DB='exit_experiment_backup_20261212_test'

async def main():
    m=json.loads((OUT/'backup_manifest.json').read_text(encoding='utf-8'))
    c=await asyncpg.connect(host='127.0.0.1',port=65439,user='atr_test_admin',database='postgres')
    try:
        exists=await c.fetchval('SELECT 1 FROM pg_database WHERE datname=$1',DB)
        if exists and '--verify-existing' not in sys.argv:
            raise RuntimeError('Test target already exists; will not overwrite')
        if not exists:await c.execute('CREATE DATABASE '+DB)
    finally:await c.close()
    log=OUT/'restore.log'
    code=0
    if not exists:
        with log.open('wb') as f:
            r=subprocess.run([str(BIN/'pg_restore.exe'),'--exit-on-error','--no-owner','--no-privileges',
                '-d',f'postgresql://atr_test_admin@127.0.0.1:65439/{DB}',m['local_path']],stdout=f,stderr=f)
        code=r.returncode
        if code:raise RuntimeError('Local restore failed; see restore.log')
    c=await asyncpg.connect(host='127.0.0.1',port=65439,user='atr_test_admin',database=DB,
        server_settings={'default_transaction_read_only':'on','TimeZone':'UTC'})
    checks={}
    try:
        for table,expected in m['tables'].items():
            docs=await c.fetch('SELECT to_jsonb(t)::text doc FROM public.'+table+' t ORDER BY doc')
            h=hashlib.sha256()
            for row in docs:
                b=row['doc'].encode();h.update(len(b).to_bytes(8,'big'));h.update(b)
            actual={'rows':len(docs),'all_columns_sha256':h.hexdigest()}
            checks[table]={'expected':expected,'restored':actual,'match':actual==expected}
            if table in m:
                # Windows/Linux collations may order JSON text differently.
                # Compare the complete parsed row multiset independently of order.
                canonical=lambda rows: sorted(json.dumps(row,sort_keys=True,separators=(',',':'),ensure_ascii=False) for row in rows)
                left=canonical(m[table]);right=canonical([json.loads(r['doc']) for r in docs])
                checks[table]['all_columns_multiset_match']=left==right
                checks[table]['canonical_sha256']=hashlib.sha256('\n'.join(right).encode()).hexdigest()
                checks[table]['match']=actual==expected or (len(docs)==expected['rows'] and left==right)
        (OUT/'restore_verification.json').write_text(json.dumps(checks,indent=2),encoding='utf-8')
        if not all(x['match'] for x in checks.values()):raise RuntimeError('Restored data mismatch')
    finally:await c.close()
    m.update(restore_tested=True,restore_database='localhost:65439/'+DB,restore_exit=code,
             restore_table_checks=checks)
    (OUT/'backup_manifest.json').write_text(json.dumps(m,ensure_ascii=False,indent=2),encoding='utf-8')
    (Path(m['local_path']).parent/'manifest.json').write_text(json.dumps(m,ensure_ascii=False,indent=2),encoding='utf-8')
    (OUT/'restore_verification.json').write_text(json.dumps(checks,indent=2),encoding='utf-8')
    print(json.dumps({'restore':m['restore_database'],'all_seven_tables_identical':True,'tables':{k:v['restored']['rows'] for k,v in checks.items()}}))

if __name__=='__main__':asyncio.run(main())

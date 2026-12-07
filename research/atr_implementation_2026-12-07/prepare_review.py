"""Build/review local patches; never applies changes to production code/DB."""
from pathlib import Path
import subprocess,json,difflib,hashlib,zipfile,html,tempfile
ROOT=Path(__file__).resolve().parents[2];OUT=Path(__file__).resolve().parent
def run(args):return subprocess.run(args,cwd=ROOT,capture_output=True,text=True,encoding='utf-8',check=True).stdout
def save(name,data):(OUT/name).write_text(json.dumps(data,ensure_ascii=False,indent=2),encoding='utf-8')
def file_diff(path,old,new,is_new=False):
    head=f'diff --git a/{path} b/{path}\n'+('new file mode 100644\n' if is_new else '')
    return head+''.join(difflib.unified_diff(old.splitlines(keepends=True),new.splitlines(keepends=True),fromfile='/dev/null' if is_new else 'a/'+path,tofile='b/'+path))
def main():
    modified=run(['git','diff','--name-only','HEAD']).splitlines()
    new=['script/atr_geometry.py','script/false_breakout_atr_reference.json','tests/test_atr_geometry.py']
    for path in new:
        p=ROOT/path;content=p.read_text(encoding='utf-8')
        if not content.endswith('\n'):p.write_text(content+'\n',encoding='utf-8')
    files=modified+new;patch=run(['git','diff','--binary','HEAD'])
    for path in new:patch+=file_diff(path,'',(ROOT/path).read_text(encoding='utf-8'),True)
    (OUT/'changes.patch').write_text(patch,encoding='utf-8',newline='\n')
    # Forward apply to copies from baseline, then compare every resulting file.
    target=Path(tempfile.mkdtemp(prefix='patch_check_',dir=OUT))
    with zipfile.ZipFile(OUT/'baseline_code.zip') as archive:
        for path in modified:
            p=target/path;p.parent.mkdir(parents=True,exist_ok=True);p.write_bytes(archive.read(path))
    prefix=target.relative_to(ROOT).as_posix()
    run(['git','apply','--check','--directory='+prefix,str(OUT/'changes.patch')])
    run(['git','apply','--directory='+prefix,str(OUT/'changes.patch')])
    for path in files:
        assert (target/path).read_bytes().replace(b'\r\n',b'\n')==(ROOT/path).read_bytes().replace(b'\r\n',b'\n'),path
    original=(ROOT/'script/strategies.py').read_text(encoding='utf-8')
    needle='        point_1_bps = admission_settings.false_breakout_point_1_offset_bps\n'
    assert original.count(needle)==1
    drain=original.replace(needle,'        # Temporary drain-only rollback: finish saved signals, admit no new ones.\n        atr_admission = False\n'+needle)
    (OUT/'rollback_drain_preview.py').write_text(drain,encoding='utf-8')
    (OUT/'drain_before_rollback.patch').write_text(file_diff('script/strategies.py',original,drain),encoding='utf-8')
    save('patch_verification.json',{'forward_apply_to_baseline':'PASS','files':files,'sha256':{path:hashlib.sha256((ROOT/path).read_bytes()).hexdigest() for path in files},'baseline_commit':json.loads((OUT/'baseline.json').read_text())['commit'],'drain_patch_applied_to_working_code':False})
    # Reference numbers must be the approved completed study, not refitted values.
    reference=json.loads((ROOT/'script/false_breakout_atr_reference.json').read_text())
    study=json.loads((ROOT/'research/atr_geometry_2026-12-07/references.json').read_text())
    config=json.loads((ROOT/'research/atr_geometry_2026-12-07/configuration_evidence.json').read_text())['pairs']
    for r in study:
        selected=reference['pairs'][r['symbol']];assert selected['reference_atr_bps']==r['reference']
        for k,v in selected['original'].items():assert v==float(config[r['symbol']][k])
    save('reference_verification.json',{'pairs':15,'matches_approved_day_medians':True,'matches_approved_original_settings':True,'config_version':reference['version']})
    (OUT/'.gitignore').write_text('pg_test_data/\nlogs/\n__pycache__/\npatch_check*/\n*.zip\n',encoding='utf-8')
    print('Patch forward application and15 approved references verified')
if __name__=='__main__':main()

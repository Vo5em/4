"""Read-only VPS fingerprint; never import application or change service state."""
import hashlib
import json
import os
from pathlib import Path
import subprocess

ROOT=Path(__file__).resolve().parents[2]
FILES=['script/engine.py','script/strategies.py','script/trade_manager.py','database/request.py','database/models.py']
REMOTE=r'''
import pathlib,hashlib,json,subprocess,os,datetime
props=subprocess.check_output(['systemctl','show','crypto-bot.service','--property=MainPID','--property=WorkingDirectory','--property=ExecMainStartTimestamp','--property=FragmentPath'],text=True)
info=dict(line.split('=',1) for line in props.splitlines() if '=' in line)
root=pathlib.Path(info['WorkingDirectory'])
files=['script/engine.py','script/strategies.py','script/trade_manager.py','database/request.py','database/models.py']
result={'service':info,'process_cwd':os.readlink('/proc/'+info['MainPID']+'/cwd'),'files':{}}
for name in files:
 p=root/name;s=p.read_text();result['files'][name]={'sha256':hashlib.sha256(p.read_bytes()).hexdigest(),'normalized_sha256':hashlib.sha256(s.encode()).hexdigest(),'mtime_utc':datetime.datetime.fromtimestamp(p.stat().st_mtime,datetime.timezone.utc).isoformat()}
s=(root/'script/engine.py').read_text();a=s.index('                payload = {');b=s.index('                try:',a)
result['engine_payload']=s[a:b]
print(json.dumps(result))
'''
done=subprocess.run(['ssh','-i',str(Path.home()/'.ssh/codex_vpn'),'-o','BatchMode=yes','-o','StrictHostKeyChecking=yes','-o','ConnectTimeout=8','root@78.17.103.67','python3 -'],input=REMOTE,text=True,capture_output=True,timeout=25)
if done.returncode:
    raise RuntimeError('Read-only VPS audit failed, SSH exit '+str(done.returncode))
data=json.loads(done.stdout)
for name in FILES:
    data['files'][name]['local_normalized_sha256']=hashlib.sha256((ROOT/name).read_text(encoding='utf-8').encode()).hexdigest()
    data['files'][name]['matches_local_before_fix']=data['files'][name]['local_normalized_sha256']==data['files'][name]['normalized_sha256']
(Path(__file__).resolve().parent/'vps_before_fix.json').write_text(json.dumps(data,ensure_ascii=False,indent=2),encoding='utf-8')
print(json.dumps(data,ensure_ascii=False,indent=2))

"""Read journal only; no service control, no application import."""
from pathlib import Path
import json,subprocess
OUT=Path(__file__).resolve().parent
REMOTE=r'''
import json,subprocess
r=subprocess.run(['journalctl','-u','crypto-bot.service','--since','2026-12-07 18:40:00 UTC','--until','2026-12-11 22:06:28 UTC','--grep','trade_lifecycle.*(OPEN_CREATED|ENTRY_CROSS_DETECTED)|Started crypto-bot|Starting crypto-bot','--output','json','--no-pager'],capture_output=True,text=True,timeout=60,check=True)
out=[]
for line in r.stdout.splitlines():
 try:
  v=json.loads(line);msg=v.get('MESSAGE','');item={'journal_timestamp':v.get('__REALTIME_TIMESTAMP'),'pid':v.get('_PID'),'message':msg}
  if 'trade_lifecycle ' in msg:item['lifecycle']=json.loads(msg.split('trade_lifecycle ',1)[1])
  out.append(item)
 except (ValueError,TypeError):pass
print(json.dumps(out))
'''
if __name__=='__main__':
    r=subprocess.run(['ssh','-i',str(Path.home()/'.ssh/codex_vpn'),'-o','BatchMode=yes','-o','StrictHostKeyChecking=yes','root@78.17.103.67','/root/4/.venv/bin/python -'],input=REMOTE,capture_output=True,text=True,encoding='utf-8',timeout=100)
    if r.returncode:raise RuntimeError(r.stderr[-1000:])
    d=json.loads(r.stdout);(OUT/'lifecycle.json').write_text(json.dumps(d,ensure_ascii=False,indent=2),encoding='utf-8');print('Captured',len(d),'journal records')

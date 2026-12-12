"""Read bounded diagnostics for observed public-TP / virtual-SL discrepancy."""
from pathlib import Path
import json,subprocess
OUT=Path(__file__).resolve().parent
REMOTE=r'''
import json,subprocess
r=subprocess.run(['journalctl','-u','crypto-bot.service','--since','2026-12-11 14:10:00 UTC','--until','2026-12-11 14:36:00 UTC','--grep','BTCUSDT|Database','-o','json','--no-pager'],capture_output=True,text=True,timeout=40,check=True)
out=[]
for line in r.stdout.splitlines():
 try:
  x=json.loads(line);msg=x.get('MESSAGE','')
  if any(k in msg.lower() for k in ['skipped','stale','snapshot','resync','error','failed','trade_lifecycle','disconnected']):out.append({'timestamp_us':x.get('__REALTIME_TIMESTAMP'),'message':msg})
 except ValueError:pass
print(json.dumps(out))
'''
if __name__=='__main__':
    r=subprocess.run(['ssh','-i',str(Path.home()/'.ssh/codex_vpn'),'-o','BatchMode=yes','-o','StrictHostKeyChecking=yes','root@78.17.103.67','/root/4/.venv/bin/python -'],input=REMOTE,capture_output=True,text=True,encoding='utf-8',timeout=70)
    if r.returncode:raise RuntimeError(r.stderr[-1000:])
    d=json.loads(r.stdout);(OUT/'case_76166_journal.json').write_text(json.dumps(d,ensure_ascii=False,indent=2),encoding='utf-8');print('records',len(d))

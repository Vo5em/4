"""Local-only orchestration; never imports or starts the bot."""
from pathlib import Path
import json,subprocess,sys,time
OUT=Path(__file__).resolve().parent
deadline=time.monotonic()+3600
while True:
    try:ready=json.loads((OUT/'tape_manifest.json').read_text()).get('complete') is True
    except (FileNotFoundError,json.JSONDecodeError):ready=False
    if ready:break
    if time.monotonic()>deadline:raise RuntimeError('Tape acquisition did not complete; no fit run')
    time.sleep(3)
with (OUT/'optimize_log.txt').open('wb') as log:
    p=subprocess.run([sys.executable,'-B',str(OUT/'optimize.py')],stdout=log,stderr=log)
if p.returncode:raise RuntimeError('Optimization failed; inspect optimize_log.txt')
print('Local optimization completed')

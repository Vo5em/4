from pathlib import Path
from datetime import datetime,timezone
import json,gzip,sys,hashlib,csv
OUT=Path(__file__).resolve().parent;ROOT=OUT.parents[1];OLD=OUT.parent/'atr_net_533_2026-12-12'
sys.path.insert(0,str(OLD))
from acquire_tapes import open_us,DAY_US
from engine import prices,net,PathData,Tape as OldTape
def read(p):return json.loads(Path(p).read_text(encoding='utf-8-sig'))
def load(n):return read(OUT/n)
def save(n,x):
    raw=json.dumps(x,ensure_ascii=False,indent=2,allow_nan=False).encode()
    (OUT/n).write_bytes(gzip.compress(raw) if n.endswith('.gz') else raw)
def csvsave(n,rows,fields=None):
    with (OUT/n).open('w',encoding='utf-8-sig',newline='') as f:
        w=csv.DictWriter(f,fieldnames=fields or list(rows[0]));w.writeheader();w.writerows(rows)
def sha(p):return hashlib.sha256(Path(p).read_bytes()).hexdigest()

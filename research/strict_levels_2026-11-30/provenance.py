"""Check earlier artifacts, local/VPS source identity, and get public tail candles."""
import sys,json,hashlib,zipfile,gzip,time
from pathlib import Path
from concurrent.futures import ThreadPoolExecutor
import requests
OUT=Path(__file__).resolve().parent;ROOT=OUT.parents[1];BASE=OUT.parent/'normalization_2026-11-30'
sys.path.insert(0,str(BASE));from study import PAIRS,ms,clean


def main():
    snap=json.loads(next(OUT.glob('database_snapshot*.json')).read_text())
    source_check={p:hashlib.sha256((ROOT/p).read_bytes().replace(b'\r\n',b'\n')).hexdigest()==h for p,h in snap['vps_source_sha256'].items()}
    previous=json.loads((BASE/'artifact_manifest.json').read_text())
    previous_bad=[p for p,h in previous.items() if hashlib.sha256((BASE/p).read_bytes()).hexdigest()!=h['sha256']]
    with zipfile.ZipFile(BASE/'normalization_research_bundle.zip') as z:bad_zip=z.testzip()
    end=ms(snap['identity']['snapshot_at'])//300000*300000
    def tail(symbol):
        resp=requests.get('https://api.bybit.com/v5/market/kline',params={'category':'linear','symbol':symbol,'interval':'5','limit':1000,'end':end-1},timeout=25).json()
        assert resp['retCode']==0
        rows=sorted([[int(r[0]),*map(float,r[1:7])] for r in resp['result']['list'] if int(r[0])+300000<=end])
        (OUT/f'tail_{symbol}.json.gz').write_bytes(gzip.compress(json.dumps(rows).encode()))
        return symbol,len(rows)
    with ThreadPoolExecutor(max_workers=4) as ex:counts=list(ex.map(tail,PAIRS))
    obj={'previous_artifact_hash_failures':previous_bad,'previous_archive_crc_error':bad_zip,'local_normalized_LF_matches_VPS':source_check,'all_source_equal_after_newline_normalization':all(source_check.values()),'VPS_trendln_matches_prior_audit':snap['vps_trendln_sha256']==hashlib.sha256((OUT.parent/'level_audit_2026-11-29/trendln_production_source.py').read_bytes()).hexdigest(),'tail_candles':counts,'tail_end_ms':end,'read_only':snap['identity']['read_only'],'service_audit':{'active':'active','pid':85779,'started_utc':'2026-11-27 06:51:16','directory':'/root/4','note':'Observed with systemctl show; service not modified'}}
    (OUT/'provenance.json').write_text(json.dumps(obj,ensure_ascii=False,indent=2),encoding='utf-8')
    print(json.dumps(obj,ensure_ascii=True))


if __name__=='__main__':main()

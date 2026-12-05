"""Validation of the research replay, not tests changing production behaviour."""
import unittest,sys,importlib.util,json,hashlib
from datetime import datetime,timezone
from experiment import *
sys.path.insert(0,str(ROOT))
from script.level_phase import analyze_level_phase,classify_level_trading_status


class ResearchTests(unittest.TestCase):
    def test_fast_trendln_matches_actual_source(self):
        spec=importlib.util.spec_from_file_location('original',OUT.parent/'level_audit_2026-11-29/trendln_production_source.py');mod=importlib.util.module_from_spec(spec);spec.loader.exec_module(mod)
        rng=np.random.default_rng(83);checked=0;phase_count=0
        for symbol in PAIRS:
            f=load(symbol)
            for j in rng.integers(8064,len(f),10):
                start=int(j)-498;h=f.high.iloc[start:j+1].to_numpy();l=f.low.iloc[start:j+1].to_numpy();c=f.close.iloc[start:j+1].to_numpy()
                orig=mod.get_horizontal_levels((l.tolist(),h.tolist()),pctbound=.002,min_touches=1,accuracy=2)
                for side,arr,reference in [(1,l,orig[0]),(-1,h,orig[1])]:
                    ours=clusters(arr,side,0);reference=sorted(reference,key=lambda r:r[0]);ours=sorted(ours,key=lambda r:r[0]);self.assertEqual(len(ours),len(reference))
                    for a,b in zip(ours,reference):self.assertEqual(a[1],tuple(b[2]));self.assertAlmostEqual(a[0],b[0],places=12)
                    for price,pivots in ours[:3]:
                        candles=[{'low':float(lo),'high':float(hi),'close':float(cl),'start_time':datetime.fromtimestamp(float(ms)/1000,timezone.utc)} for lo,hi,cl,ms in zip(l,h,c,f.ms.iloc[start:j+1])]
                        phase_data=analyze_level_phase(price,candles)
                        gate=classify_level_trading_status({'price':price,'type':'SUPPORT' if side==1 else 'RESISTANCE',**phase_data},float(c[-1]),price*1e-12,price_fresh=True,snapshot_fresh=True)
                        status,boundary,_=phase(price,side,h,l,c)
                        self.assertEqual(status,gate['trading_status']);phase_count+=1
                checked+=1
        write('fast_replay_validation.json',{'snapshots':checked,'phase_classifications':phase_count,'extrema_prices_and_pivot_lists_exact':True,'phase_gates_match':True,'assumptions':'499 closed bars, accuracy2, pctbound.002, min_touches1, valid fresh close, zero tick band'})

    def test_three_bars_and_reset(self):
        raw=[[i*300000,100,100.1,99.9,100,1,100] for i in range(8110)]
        raw[8080][3]=98;raw[8081][3]=97
        f=features(raw);rr=swing_candidates(f,3)
        old=next(r for r in rr if r['pivot']==8080 and r['side']==1);new=next(r for r in rr if r['pivot']==8081 and r['side']==1)
        self.assertFalse(old['survived']);self.assertTrue(new['survived']);self.assertEqual(new['available'],8084)
        self.assertFalse(any(r['pivot']==8081 for r in swing_candidates(features(raw[:8084]),3)))

    def test_no_future_candidate_or_unit_changes(self):
        f=load('APTUSDT');raw=json.loads(gzip.decompress((BASE/'candles/APTUSDT_5m.json.gz').read_bytes()))['candles']
        cut=10000;prefix=swing_candidates(features(raw[:cut]));full=[r for r in swing_candidates(f) if r['available']<cut]
        self.assertEqual(prefix,full)
        d_prefix,_=alternating(features(raw[:cut]),'APTUSDT');d_full,_=alternating(f,'APTUSDT')
        self.assertEqual(d_prefix,[r for r in d_full if r['available']<cut])

    def test_wick_is_not_break_and_confirmed_break_persists(self):
        f=pd.DataFrame({'high':[101.]*12,'low':[99.]*12,'close':[100.]*12,'ATR14':[100.]*12,'ER48':[.1]*12,'end_ms':np.arange(12)*300000})
        e=row('TEST','C',0,1,100.,1,100.)
        one=evaluate(e,f,True);self.assertFalse(one['break_until_end'])
        f.loc[3:4,'close']=99.
        broken=evaluate(e,f,True);self.assertTrue(broken['break_until_end']);self.assertEqual(broken['native_break_index'],4)
        f.loc[5:,'close']=102.
        after_reclaim=evaluate(e,f,True);self.assertEqual(after_reclaim['native_break_index'],4);self.assertEqual(e['side'],1)

    def test_source_unchanged(self):
        snapshot=json.loads(next(OUT.glob('database_snapshot*.json')).read_text())
        for p,h in snapshot['local_source_sha256'].items():self.assertEqual(hashlib.sha256((ROOT/p).read_bytes()).hexdigest(),h)


if __name__=='__main__':unittest.main(verbosity=2)

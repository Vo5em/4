from common import *
import numpy as np
def main():
    (OUT/'tapes').mkdir(exist_ok=True)
    (OUT/'inputs.json').write_bytes((OLD/'inputs.json').read_bytes())
    oldp=read(OLD/'protocol.json');manifest=read(OLD/'tape_manifest.json')
    globalcut=int(datetime.fromisoformat(oldp['price_cutoff_utc']).timestamp()*1e6)
    rows=load('inputs.json');coverage={}
    for symbol in sorted({r['symbol'] for r in rows}):
        archives=[m for m in manifest['series'] if m.get('available') and m['symbol']==symbol]
        bars=json.loads(gzip.decompress((OLD/'candles'/(symbol+'_1m.json.gz')).read_bytes()))['candles']
        lastday=max(int(datetime.fromisoformat(m['day']+'T00:00:00+00:00').timestamp()*1e6)+DAY_US for m in archives)
        end=min(globalcut,max(lastday,int(bars[-1][0])*1000+60000000))
        coverage[symbol]={'cut_us':end,'cut_utc':datetime.fromtimestamp(end/1e6,timezone.utc).isoformat(),'archives':len(archives),'minute_first_ms':int(bars[0][0]),'minute_last_ms':int(bars[-1][0])}
    files=['script/false_breakout_atr_exits.json','script/atr_exits.py','script/trade_manager.py','script/engine.py','script/strategies.py','script/atr_geometry.py','script/wall_tracker.py','database/request.py','database/models.py']
    protocol={'cohort_n':533,'inputs_sha256':sha(OUT/'inputs.json'),'cohort_sha256':oldp['cohort_sha256'],'windows_minutes':[5,10,15,20,30,45,60,120],
      'movement_levels_ATR':[.25,.5,.75,1,1.5,2,3],'ATR_sources':{'saved_scenario_frozen':85,'Entry_reconstructed_499_closed5m_RMA14':448},
      'primary_edge_test':'Symmetric1ATR favorable-first minus adverse-first per all Entries at30min;45min secondary. Day sign-flip p-values and day-block bootstrap; BH across15pairs x2windows. Min30Entries and6UTC Entry-days for an evidence label.',
      'seed':5331312,'bootstrap_repetitions':10000,'sign_flip_repetitions':20000,'coefficients':oldp['coefficients'],'refinement_multipliers':oldp['refinement_multipliers'],
      'optimization_A':'Max SUM conservative Net among configurations with every fitted Entry resolved; uncapped risk, control only.',
      'optimization_B':'Require all fitted outcomes resolved, full Net>0 and Net after removing top3 positive trades>0; maximize that trimmed Net; planned SL net loss<=30.',
      'optimization_C':'Require all fitted outcomes resolved, full Net>0, Net after removing top3 positive trades>0, planned SL net loss<=30; maximize definite profitable TP-first by30 / ALL Entries, tie45, tie trimmed Net.',
      'risk_control':'A_RISK30 independently maximizes Net with planned SL loss including tick rounding and both fees<=30; not liquidation.',
      'all_variants':'Require tick-rounded TP Net>0 for every fitted Entry. Independent axes, no imposed RR. No entry removal by results. Unknown is never assigned zero.',
      'validation':'70/30 chronological within pair, purge fixed120min overlap; train price cutoff strictly before first late Entry, require train exits before cutoff; train-only local refinement. Reused historical periods, not fresh independent validation.',
      'horizon':'NO TIMEOUT, NO48h limit; follow until first TP/SL or pair-specific continuous cached-data cutoff. No forced end exit.',
      'costs':'750USDT notional,30margin,25x; Maker3.6bps on entry and3.6bps on exit notional. Sensitivities+1/+2bps each side, first public print on matched subset. No invented funding/queue/liquidation.',
      'production_files_before':{n:sha(ROOT/n) for n in files},'production_modified':False,'network_downloads':0,'coverage':coverage}
    save('protocol.json',protocol);save('coverage.json',coverage)
    save('current_configuration.json',read(ROOT/'script/false_breakout_atr_exits.json'))
    print('Frozen533, source85+448; local-only coverage',len(coverage))
if __name__=='__main__':main()

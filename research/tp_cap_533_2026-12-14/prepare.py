"""ATR facts first; pure extraction of the previously documented reconstruction."""
from support import *
import ast,bisect,collections
def ms(s):
    if isinstance(s,(int,float)):return int(s)
    return int(datetime.fromisoformat(s.replace('Z','+00:00')).timestamp()*1000) if s else None
def main():
    OUT.mkdir(exist_ok=True);(OUT/'inputs.json').write_bytes((SOURCE/'inputs.json').read_bytes());rows=load('inputs.json')
    path=ROOT/'research/historical_entry_inventory_2026-12-12/audit.py';tree=ast.parse(path.read_text(encoding='utf-8'));functions=[n for n in tree.body if isinstance(n,ast.FunctionDef) and n.name in ['load_candles','atr_at']]
    scope={'ROOT':ROOT,'collections':collections,'json':json,'gzip':gzip,'hashlib':hashlib,'bisect':bisect};exec(compile(ast.Module(body=functions,type_ignores=[]),str(path),'exec'),scope)
    series,origins,conflicts=scope['load_candles']();facts=[]
    for r in rows:
        at_entry=scope['atr_at'](series,r['symbol'],r['open_ms'],conflicts);at_bar=scope['atr_at'](series,r['symbol'],ms(r['atr_candle_end']),conflicts)
        saved=r['atr_source']=='saved_scenario_frozen';atrbps=r['atr_price']/r['fill']*10000
        facts.append({'id':r['id'],'symbol':r['symbol'],'side':r['side'],'opened_at':r['opened_at'],'Entry_price':r['fill'],'ATR_source':r['atr_source'],'used_ATR_price':r['atr_price'],'ATR_bps':atrbps,
            'reconstructed_Entry_ATR_price':at_entry['price'] if at_entry else None,'reconstructed_saved_bar_ATR_price':at_bar['price'] if at_bar else None,
            'saved_same_bar_relative_diff_pct':(at_bar['price']/r['atr_price']-1)*100 if saved and at_bar else None,
            'saved_same_bar_difference_bps':(at_bar['price']-r['atr_price'])/r['fill']*10000 if saved and at_bar else None,
            'Entry_vs_used_relative_diff_pct':(at_entry['price']/r['atr_price']-1)*100 if at_entry else None,
            'reconstructed_candle_end_ms':at_entry['bar_end'] if at_entry else None})
    summary=[];equiv=[]
    for symbol in sorted({r['symbol'] for r in rows}):
        rr=[r for r in facts if r['symbol']==symbol];a=np.array([r['ATR_bps'] for r in rr]);paired=[r for r in rr if r['saved_same_bar_relative_diff_pct'] is not None]
        d={'symbol':symbol,'n':len(a),'saved_n':sum(r['ATR_source']=='saved_scenario_frozen' for r in rr),'mean_ATR_bps':float(a.mean()),'median_ATR_bps':float(np.median(a)),'min_ATR_bps':float(a.min()),'max_ATR_bps':float(a.max()),
            'p10':float(np.quantile(a,.1)),'p25':float(np.quantile(a,.25)),'p75':float(np.quantile(a,.75)),'p90':float(np.quantile(a,.9)),
            'max_min_ratio':float(a.max()/a.min()),'CV':float(a.std()/a.mean()),'paired_same_bar_n':len(paired),
            'paired_median_relative_diff_pct':float(np.median([r['saved_same_bar_relative_diff_pct'] for r in paired])) if paired else None,
            'paired_max_abs_relative_diff_pct':max((abs(r['saved_same_bar_relative_diff_pct']) for r in paired),default=None)}
        summary.append(d);equiv.append({'symbol':symbol,'median_ATR_bps':d['median_ATR_bps'],**{str(cap)+'bps_in_ATR':cap/d['median_ATR_bps'] for cap in [25,50,75,100,150]}})
    csvsave('ATR_per_entry.csv',facts);csvsave('ATR_summary.csv',summary);save('ATR_summary.json',summary);csvsave('bps_equivalents.csv',equiv);save('ATR_5m_sources.json',origins)
    oldprotocol=read(SOURCE/'protocol.json');files=oldprotocol['production_files_before'];caps=[25,50,75,100,150]
    protocol={'inputs_sha256':sha(OUT/'inputs.json'),'cohort_n':533,'source':str(SOURCE),'caps_bps':caps,'primary_cap_bps':100,'models':['dynamic','fixed'],
        'coefficients':oldprotocol['coefficients'],'refinement_multipliers':[.8,.9,1,1.1,1.2],
        'TP_axis_anchors':'For each fit sample and cap add cap/ATR_bps at min,p10,p25,median,p75,p90,max, and maximum fixed feasible multiplier (8decimals floored). Sample-specific anchors use training only in validation.',
        'rounding':'Original outward ATR TP/SL ticks. Dynamic cap alone clips rounded TP to floor(long cap price)/ceil(short cap price), i.e. inside the cap. Fixed never clips; reject any fit Entry above cap after outward rounding.',
        'selection':'Max lower Net after subtracting top3 positive trade Nets per pair; all fitted outcomes resolved, every TP net>0, every planned SL loss including basefees<=30. Mark stable only if full lower Net>0 and trimmed lower Net>0. If none stable, diagnostic best admissible still reported and counted as FAILED, not recommended.',
        'no_admissible':'Explicit NO_FEASIBLE_CONFIG, no zero PnL. Compare caps on same configured Entry sets; dynamic diagnostic all15 where possible includes failed pairs, does not drop losses.',
        'validation':'70/30 chronological within pair, same fixed120min boundary purge as preceding study, training prices cut strictly before first late Entry. Numerical parameters and cap ranking use training only. Late fixed-cap or SL-risk violations reported without clipping or refitting.',
        'horizon':'No TIME30/45/48h limit; same cached-data cutoffs per pair as preceding full-history study; unknown not closed or assigned0.',
        'costs':'N750,margin30,25x,entry Maker3.6bps + exit Maker3.6bps on exit notional. Sensitivities+1/+2bps each side.',
        'research_only':True,'production_files_before':{n:sha(ROOT/n) for n in files},'audit_source_sha256':sha(path),'ATR_Entry_vs_saved':'Saved85 vs reconstructed same saved candle endpoint isolates reconstruction; Entry reconstruction vs saved mixes real ATR drift and method. Reconstructed448 reproduce original Entry ATR; not independent validation.'}
    save('protocol.json',protocol);save('current_configuration.json',read(ROOT/'script/false_breakout_atr_exits.json'))
    print('533 ATR rows; saved',sum(r['saved_n'] for r in summary),'same-bar comparisons',sum(r['paired_same_bar_n'] for r in summary),'conflicts',len(conflicts))
if __name__=='__main__':main()

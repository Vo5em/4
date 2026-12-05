"""Historical audit only: immutable DB facts plus explicitly labelled candle reconstructions."""
from datetime import datetime,timezone
import bisect,gzip,importlib.util,json,sys,warnings
from pathlib import Path
from collections import Counter

OUT=Path(__file__).resolve().parent;ROOT=OUT.parents[1]
sys.path.insert(0,str(ROOT))
from script.level_phase import analyze_level_phase
PAIRS='1000PEPEUSDT ADAUSDT APTUSDT ARBUSDT AVAXUSDT BTCUSDT DOGEUSDT DOTUSDT LINKUSDT LTCUSDT NEARUSDT OPUSDT SOLUSDT SUIUSDT XRPUSDT'.split()


def dt(v):return datetime.fromisoformat(v.replace('Z','+00:00')).astimezone(timezone.utc)
def ms(v):return int(dt(v).timestamp()*1000)
def decode(v):return json.loads(v) if isinstance(v,str) else v
def load(symbol,interval):return json.loads(gzip.decompress((OUT/'candles'/f'{symbol}_{interval}m.json.gz').read_bytes()))['candles']
def as_phase(rows):return [{**r,'start_time':datetime.fromtimestamp(r['ms']/1000,tz=timezone.utc)} for r in rows]


def main():
    warnings.filterwarnings('ignore',category=SyntaxWarning)
    spec=importlib.util.spec_from_file_location('production_trendln_audit',OUT/'trendln_production_source.py')
    trendln=importlib.util.module_from_spec(spec);spec.loader.exec_module(trendln)
    source=sorted(OUT.glob('database_snapshot_*.json'))[-1]
    data=json.loads(source.read_text(encoding='utf-8'))
    settings={r['symbol']:r for r in data['trading_pairs']}
    five={s:load(s,5) for s in {r['symbol'] for r in data['virtual_trades']}}
    cache={};audits=[]
    for r in sorted(data['virtual_trades'],key=lambda t:t['id']):
        m=decode(r['strategy_metadata']);s=(m or {}).get('scenario') or {}
        record={'id':r['id'],'symbol':r['symbol'],'status':r['status'],'db':r,
                'scenario':s,'metadata_present':isinstance(m,dict),
                'physical_complete':all(r.get(k) is not None for k in ('historical_level_price','historical_level_type','historical_level_status','wall_level_distance_bps')),
                'flags':[],'reconstructions':[]}
        if not record['physical_complete']:
            record['flags']=['missing_recorded_snapshot_legacy']
            audits.append(record);continue
        p=settings[r['symbol']];level=float(r['historical_level_price'])
        record['physical_json_consistency']={
            'price':abs(level-float(s['level_price']))<=level*1e-12,
            'type':r['historical_level_type']==s.get('level_type'),
            'status':r['historical_level_status']==s.get('level_status'),
            'distance':abs(float(r['wall_level_distance_bps'])-float(s['level_distance_bps']))<1e-10,
            'detected_at':bool(r['historical_level_detected_at']) and dt(r['historical_level_detected_at'])==dt(s['level_detected_at'])}
        record['distance_check_bps']=abs(float(r['wall_price'])-level)/level*10000
        record['recorded_pivot_count']=s.get('touch_count')
        record['point1_return_still_beyond_level']=(float(s['point_1'])<level if r['side']=='long' else float(s['point_1'])>level)
        cutoff=ms(r['historical_level_detected_at'])
        candles=[c for c in five[r['symbol']] if c['ms']+300000<=cutoff]
        phase_args={k:float(p[name]) if k not in ('break_confirm_candles','touch_min_separation_candles') else int(p[name]) for k,name in (
            ('break_confirm_bps','historical_level_break_confirm_bps'),('break_confirm_candles','historical_level_break_confirm_candles'),
            ('touch_zone_bps','historical_level_touch_zone_bps'),('touch_reset_bps','historical_level_touch_reset_bps'),
            ('touch_min_separation_candles','historical_level_touch_min_separation_candles'))}
        for length in (499,500):
            window=candles[-length:]
            assert all(c['ms']+300000<=cutoff for c in window)
            key=(r['symbol'],cutoff,length)
            if key not in cache:
                cache[key]=trendln.get_horizontal_levels(([c['low'] for c in window],[c['high'] for c in window]),
                    pctbound=float(p['historical_level_pctbound']),extmethod=p['historical_level_extmethod'],
                    accuracy=int(p['historical_level_accuracy']),min_touches=int(p['historical_level_min_touches']))
            candidates=cache[key][0 if r['historical_level_type']=='SUPPORT' else 1]
            closest=min(candidates,key=lambda c:abs(c[0]-level)) if candidates else None
            matched=bool(closest and abs(closest[0]-level)/level*10000<1e-6)
            phase=analyze_level_phase(level,as_phase(window),**phase_args)
            scenario_cut=ms(s['created_at'])
            since=[c for c in five[r['symbol']] if c['ms']+300000>cutoff and c['ms']+300000<=scenario_cut]
            at_scenario=analyze_level_phase(level,as_phase(window+since),**phase_args)
            expected='above' if r['historical_level_type']=='SUPPORT' else 'below'
            entry={
                'window_length':length,'actual_candles':len(window),
                'window_start_utc':datetime.fromtimestamp(window[0]['ms']/1000,tz=timezone.utc).isoformat(),
                'last_closed_end_utc':datetime.fromtimestamp((window[-1]['ms']+300000)/1000,tz=timezone.utc).isoformat(),
                'no_future_candles':True,'level_price_matched':matched,
                'pivot_count_matched':matched and closest[1]==s.get('touch_count'),
                'nearest_reconstructed_level':closest[0] if closest else None,
                'phase_at_calculation':{k:phase.get(k) for k in ('phase_origin_known','current_phase_side','current_phase_touch_count','last_confirmed_transition_at','confirmed_transitions')},
                'phase_at_scenario':{k:at_scenario.get(k) for k in ('phase_origin_known','current_phase_side','current_phase_touch_count','last_confirmed_transition_at')},
                'phase_matches_type_at_calculation':phase['current_phase_side']==expected,
                'phase_matches_type_at_scenario':at_scenario['current_phase_side']==expected,
                'settings_source':'current DB settings; exact historical input window/settings not logged'}
            if matched:
                idxs=closest[2];prices=[window[i]['low' if r['historical_level_type']=='SUPPORT' else 'high'] for i in idxs]
                entry['pivot_prices']=prices
                entry['pivot_times_utc']=[datetime.fromtimestamp(window[i]['ms']/1000,tz=timezone.utc).isoformat() for i in idxs]
                entry['cluster_span_bps']=(max(prices)-min(prices))/level*10000
                entry['minimum_pivot_distance_from_mean_bps']=min(abs(v-level)/level*10000 for v in prices)
            record['reconstructions'].append(entry)
        primary=record['reconstructions'][0]
        if s.get('touch_count',0)==1:record['flags'].append('single_pivot_recorded')
        if not any(x['pivot_count_matched'] for x in record['reconstructions']):record['flags'].append('not_reproduced_under_499_or_500_current_settings')
        if not primary['phase_matches_type_at_calculation']:record['flags'].append('reconstructed_phase_conflicts_with_type_at_calculation')
        if not primary['phase_matches_type_at_scenario']:record['flags'].append('reconstructed_phase_conflicts_before_scenario')
        if primary['phase_at_calculation']['current_phase_touch_count'] in (0,None):record['flags'].append('reconstructed_no_phase_touch')
        if primary.get('cluster_span_bps',0)>2*float(p['historical_level_touch_zone_bps']):record['flags'].append('wide_pivot_cluster')
        if any(not v for v in record['physical_json_consistency'].values()):record['flags'].append('physical_json_mismatch')
        record['reconstruction_warning']='Candle-derived hypothesis, not a saved decision snapshot; 499 is usual limit=500 minus current incomplete candle, 500 is sensitivity only.'
        audits.append(record)

    selected={};coverage=[]
    def choose(r,role):selected.setdefault(r['id'],{'id':r['id'],'roles':[]})['roles'].append(role)
    for symbol in PAIRS:
        all_rows=[r for r in audits if r['symbol']==symbol and r['status']=='closed']
        usable=[r for r in all_rows if r['physical_complete']]
        if len(all_rows)<=4:
            for r in all_rows:choose(r,'все доступные сделки при малой истории')
        elif usable:
            choose(min(usable,key=lambda x:(float(x['db']['wall_level_distance_bps']),x['id'])),'минимальное сохранённое расстояние')
            choose(max(usable,key=lambda x:(float(x['db']['wall_level_distance_bps']),-x['id'])),'большое расстояние: максимум по паре')
            chronological=sorted(usable,key=lambda x:(x['db']['created_at'],x['id']))
            middle=(len(chronological)-1)/2
            order=sorted(range(len(chronological)),key=lambda i:(abs(i-middle),i))
            ordinary=next((chronological[i] for i in order if chronological[i]['id'] not in selected),chronological[order[0]])
            choose(ordinary,'обычный: середина хронологии, без использования PnL')
            suspects=[r for r in usable if r['flags']]
            if suspects:
                suspicious=min(suspects,key=lambda r:(0 if 'reconstructed_phase_conflicts_before_scenario' in r['flags'] else 1,
                    0 if 'single_pivot_recorded' in r['flags'] else 1,r['db']['created_at'],r['id']))
                choose(suspicious,'кандидат для проверки: '+', '.join(suspicious['flags']))
        coverage.append({'symbol':symbol,'closed':len(all_rows),'complete_closed':len(usable),
                         'legacy_missing_closed':len(all_rows)-len(usable),'selected_ids':[k for k in selected if any(r['id']==k for r in all_rows)]})
    result={'snapshot_source':str(source),'coverage':coverage,'selected':list(selected.values()),'trades':audits,
            'flag_counts':dict(Counter(f for r in audits for f in r['flags'])),
            'reproduced_price_and_pivots_any_window':sum(any(x['pivot_count_matched'] for x in r['reconstructions']) for r in audits),
            'filled_rows':sum(r['physical_complete'] for r in audits)}
    (OUT/'trade_audit.json').write_text(json.dumps(result,ensure_ascii=False,indent=2,default=str),encoding='utf-8')
    print(json.dumps({k:v for k,v in result.items() if k not in ('trades',)},ensure_ascii=False,indent=2))


if __name__=='__main__':main()

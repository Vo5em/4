"""Necessary-condition audit; missing book evidence never becomes a PASS."""
import bisect,collections,csv,gzip,hashlib,json,math,sys
from datetime import datetime,timezone,timedelta
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[2]))
from inventory import stamp
from script.atr_geometry import ATRGeometry,REFERENCE,REFERENCE_PAIRS
from script.trade_levels import calculate_false_breakout_points
from script.level_phase import analyze_level_phase

ROOT=Path(__file__).resolve().parents[2];OUT=Path(__file__).resolve().parent
def read(p):return json.loads(Path(p).read_text(encoding='utf-8-sig'))
def number(x):
    try:return float(x) if x is not None and math.isfinite(float(x)) else None
    except (ValueError,TypeError):return None
def ms(x):
    d=stamp(x);return int(d.timestamp()*1000) if d else None

def load_candles():
    series=collections.defaultdict(dict);origins=collections.defaultdict(list);conflicts=[]
    for folder in ('atr_geometry_2026-12-07','audit7d_2026-12-03','atr_live_audit_2026-12-09','atr_profitability_2026-12-12'):
        for path in sorted((ROOT/'research'/folder/'candles').glob('*_5m.json.gz')):
            symbol=path.name.split('_5m')[0];data=json.loads(gzip.open(path,'rt',encoding='utf-8').read())
            rows=data.get('candles',[]) if isinstance(data,dict) else data
            origins[symbol].append({'path':path.relative_to(ROOT).as_posix(),'sha256':hashlib.sha256(path.read_bytes()).hexdigest(),'rows':len(rows)})
            for row in rows:
                t=int(row[0]);values=tuple(float(x) for x in row[1:5])
                if t in series[symbol] and series[symbol][t]!=values:conflicts.append((symbol,t))
                series[symbol][t]=values
    result={s:(sorted(d),d) for s,d in series.items()}
    return result,origins,set(conflicts)

def atr_at(series,symbol,when,conflicts):
    if when is None or symbol not in series:return None
    starts,data=series[symbol];end=bisect.bisect_right(starts,when-300000)
    window=starts[max(0,end-499):end]
    if len(window)<250 or any(b-a!=300000 for a,b in zip(window,window[1:])):return None
    if window[-1]+300000!=when//300000*300000:return None
    if any((symbol,t) in conflicts for t in window):return None
    tr=[];previous=None
    for t in window:
        o,h,l,c=data[t]
        if not (0<l<=min(o,c)<=max(o,c)<=h):return None
        tr.append(max(h-l,abs(h-previous),abs(l-previous)) if previous is not None else h-l);previous=c
    value=sum(tr[:14])/14
    for x in tr[14:]:value+=(x-value)/14
    return {'price':value,'bps':value/previous*10000,'bar_end':window[-1]+300000,'warmup_bars':len(window),'method':'closed_5m_RMA14_last499'}

def tape_inventory():
    intervals=collections.defaultdict(list);receipts=[]
    for path in sorted((ROOT/'research/atr_fee_net_2026-12-12/ticks').glob('*.json')):
        meta=read(path)
        if not meta.get('available'):continue
        raw=ROOT/'research/market_archive_cache'/Path(meta['raw_path']).name
        h=hashlib.sha256()
        if raw.exists():
            with raw.open('rb') as f:
                for block in iter(lambda:f.read(2**20),b''):h.update(block)
        npz=path.with_suffix('.npz')
        valid=raw.exists() and h.hexdigest()==meta['sha256_raw'] and meta.get('gzip_CRC_EOF') is True
        compressed_valid=npz.exists() and hashlib.sha256(npz.read_bytes()).hexdigest()==meta.get('npz_sha256')
        receipt={'symbol':meta['symbol'],'day':meta['day'],'raw_path':raw.relative_to(ROOT).as_posix(),'raw_sha_matches':valid,'npz_sha_matches':compressed_valid,'first_us':meta.get('first_us'),'last_us':meta.get('last_us')}
        receipts.append(receipt)
        if valid:
            start=ms(meta['day']+'T00:00:00+00:00');intervals[meta['symbol']].append((start,start+86400000))
    def covers(symbol,start,end):
        if start is None or end is None or end<start:return False
        cursor=start
        for lo,hi in sorted(intervals[symbol]):
            if hi<=cursor:continue
            if lo>cursor:return False
            cursor=max(cursor,hi)
            if cursor>end:return True
        return False
    return receipts,covers

def journal_inventory(trades):
    needed={t['row'].get('wall_id') for t in trades};found=collections.defaultdict(list);sources=[];seen=set()
    paths=[]
    for folder in ('audit7d_2026-12-03','signal_quality_2026-12-06','atr_live_audit_2026-12-09','atr_profitability_2026-12-12'):
        paths.extend((ROOT/'research'/folder/'journals').glob('*.gz'))
    paths.extend((ROOT/'backups').glob('false_breakout_scenarios*.jsonl'))
    for path in sorted(paths):
        digest=hashlib.sha256(path.read_bytes()).hexdigest()
        if digest in seen:continue
        seen.add(digest);n=0;matched=0
        stream=gzip.open(path,'rt',encoding='utf-8') if path.suffix=='.gz' else path.open(encoding='utf-8')
        with stream:
            for line_no,line in enumerate(stream,1):
                try:r=json.loads(line)
                except ValueError:continue
                n+=1
                if r.get('wall_id') in needed:
                    found[r['wall_id']].append({'path':path.relative_to(ROOT).as_posix(),'line':line_no,'event':r.get('event'),'at':r.get('at'),'keys':sorted(r)})
                    matched+=1
        sources.append({'path':path.relative_to(ROOT).as_posix(),'sha256':digest,'events':n,'matched_events':matched})
    return found,sources

def main():
    trades=read(OUT/'unique_trades.json');sources=read(OUT/'sources.json');current=read(OUT/'current_readonly_snapshot.json')
    settings={x['symbol']:x for x in current['data']['trading_pairs']};closed=[t for t in trades if t['row']['status']=='closed']
    candles,candle_sources,conflicts=load_candles();tapes,covers=tape_inventory();journals,journal_sources=journal_inventory(closed)
    ref_end=ms(REFERENCE['reference_end_utc']);results=[]
    for t in closed:
        r=t['row'];symbol=r['symbol'];p=settings[symbol];metadata=r.get('strategy_metadata') or {};metadata=metadata if isinstance(metadata,dict) else {}
        sc=metadata.get('scenario') or {};reasons=[];missing=[];passed=[];flags=[]
        opened=ms(r.get('opened_at'));created=ms(sc.get('created_at'));pending=ms(r.get('created_at'));p1=ms(sc.get('point_1_reached_at'));p2=ms(sc.get('point_2_reached_at'));end=ms(r.get('closed_at'))
        # A current-code causal guard, independent of old P1/Scanner geometry.
        if opened is not None and opened<ref_end:reasons.append('ATR_REFERENCE_NOT_YET_KNOWN')
        elif created is not None and created<ref_end:reasons.append('ATR_REFERENCE_NOT_YET_KNOWN_AT_SCENARIO')
        frozen=sc.get('atr_geometry') or metadata.get('atr_geometry');geometry=None;frozen_valid=False
        if frozen:
            try:
                geometry=ATRGeometry.from_metadata(frozen)
                assert geometry.symbol==symbol and geometry.as_metadata()==frozen
                assert frozen.get('configuration_sha256')==__import__('script.atr_geometry',fromlist=['CONFIG_HASH']).CONFIG_HASH
                geometry.require_current(stamp(sc.get('created_at')))
                frozen_valid=True;passed.append('FROZEN_ATR_CHECKSUM_AND_TIME')
            except (ValueError,AssertionError,TypeError):flags.append('FROZEN_ATR_INVALID_OR_DIFFERENT')
        entry_atr=atr_at(candles,symbol,opened,conflicts);scenario_atr=atr_at(candles,symbol,created,conflicts)
        # Scalar snapshots are facts about the original selected wall. Recomputing
        # the side median under a changed radius still requires the raw book.
        wall_notional=number(sc.get('wall_size',r.get('wall_size')))
        if wall_notional is not None:
            if wall_notional<float(p['min_wall_notional_usdt']):reasons.append('WALL_NOTIONAL_BELOW_CURRENT_MIN')
            else:passed.append('WALL_NOTIONAL_AT_SAVED_SCENARIO')
        wall_first=ms(str(r.get('wall_id') or '').split(':',3)[-1])
        physical_age=(created-wall_first)/1000 if created is not None and wall_first is not None else None
        if physical_age is not None and 0<=physical_age<max(40,float(p['min_wall_age_seconds']))-0.001:reasons.append('PHYSICAL_WALL_AGE_BELOW_STABLE_MIN')
        level_status=sc.get('level_status') or r.get('historical_level_status')
        if level_status is not None and level_status!='ACTIVE':reasons.append('SELECTED_LEVEL_NOT_ACTIVE')
        if sc.get('trading_filter_eligible') is False:reasons.append('SELECTED_LEVEL_INELIGIBLE')
        if level_status=='ACTIVE':passed.append('SAVED_LEVEL_ACTIVE')
        current_atr_bps=geometry.atr_bps if frozen_valid else scenario_atr['bps'] if scenario_atr else None
        distance=number(sc.get('level_distance_bps',r.get('wall_level_distance_bps')));allowed_distance=None;phase=None
        ratio_comparable=False;grid_matches=None
        if current_atr_bps is not None and created is not None and created>=ref_end:
            applied={k:v*current_atr_bps/REFERENCE_PAIRS[symbol]['reference_atr_bps'] for k,v in REFERENCE_PAIRS[symbol]['original'].items()}
            wall=number(sc.get('wall_price',r.get('wall_price')));tick=number(sc.get('geometry_tick_size',r.get('tick_size')))
            if wall and tick and sc.get('point_1') is not None and sc.get('point_2') is not None:
                try:
                    ep1,ep2=calculate_false_breakout_points(wall_side=sc.get('wall_side',r.get('wall_side')),wall_price=wall,tick_size=tick,
                        point_1_offset_bps=applied['false_breakout_point_1_offset_bps'],point_2_distance_bps=applied['false_breakout_point_2_distance_bps'])
                    grid_matches=abs(float(ep1)-float(sc['point_1']))<=tick*.01 and abs(float(ep2)-float(sc['point_2']))<=tick*.01
                    if not grid_matches:flags.append('OLD_POINT_GRID_DIFFERS_FROM_CURRENT_ATR')
                except (ValueError,ArithmeticError):flags.append('GRID_NOT_RECONSTRUCTIBLE')
            if frozen_valid:ratio_comparable=True
            allowed_distance=applied['max_wall_level_distance_bps']
            if distance is not None and distance>applied['max_wall_level_distance_bps']+1e-7:reasons.append('SAVED_WALL_LEVEL_DISTANCE_EXCEEDS_CURRENT_ATR_LIMIT')
        ratio=number(sc.get('wall_ratio',r.get('wall_ratio')))
        if ratio_comparable and ratio is not None and ratio<float(p['min_wall_ratio']):reasons.append('WALL_RATIO_BELOW_CURRENT_MIN_SAME_ATR_RADIUS')
        elif not ratio_comparable:missing.append('SIDE_MEDIAN_UNDER_CURRENT_ATR_RADIUS')
        age=(opened-p1)/1000 if p1 is not None and opened is not None else None
        if frozen_valid and grid_matches and age is not None and age>=600:reasons.append('P1_TO_ENTRY_GE_600_SAME_GRID')
        if pending is not None and opened is not None and opened-pending>=900000:reasons.append('PENDING_TO_ENTRY_GE_900')
        if frozen_valid and grid_matches and created is not None and p2 is not None and p2-created>=float(p['false_breakout_observation_timeout_seconds'])*1000:reasons.append('POINT2_GE_CURRENT_OBSERVATION_LIMIT')
        if frozen_valid and symbol in candles and number(sc.get('level_price')):
            starts,data=candles[symbol];cutoff=ms(geometry.candle_end);idx=bisect.bisect_right(starts,cutoff-300000);window=starts[max(0,idx-499):idx]
            if (len(window)>=250 and window[-1]+300000==cutoff and all(b-a==300000 for a,b in zip(window,window[1:]))
                    and not any((symbol,t) in conflicts for t in window)):
                bars=[dict(start_time=datetime.fromtimestamp(t/1000,timezone.utc),open=data[t][0],high=data[t][1],low=data[t][2],close=data[t][3]) for t in window]
                ap=dict(geometry.applied_parameters)
                value=analyze_level_phase(float(sc['level_price']),bars,
                    break_confirm_bps=ap['historical_level_break_confirm_bps'],break_confirm_candles=int(p['historical_level_break_confirm_candles']),
                    touch_zone_bps=ap['historical_level_touch_zone_bps'],touch_reset_bps=ap['historical_level_touch_reset_bps'],
                    touch_min_separation_candles=int(p['historical_level_touch_min_separation_candles']))
                phase={k:value.get(k) for k in ('phase_origin_known','current_phase_side','current_phase_touch_count','last_confirmed_transition_at')}
                phase['expected_side']='above' if sc.get('level_type')=='SUPPORT' else 'below'
                phase['closed_bar_end']=geometry.candle_end
                phase['partial_status_consistent']=phase['phase_origin_known'] is True and phase['current_phase_side']==phase['expected_side'] and (phase['current_phase_touch_count'] or 0)>=1
                if phase['partial_status_consistent']:passed.append('RECONSTRUCTED_CLOSED_CANDLE_PHASE')
                else:flags.append('PHASE_RECONSTRUCTION_DISAGREES_REQUIRES_WINDOW_PROVENANCE')
        if not frozen_valid:missing.append('ORIGINAL_FROZEN_ATR_AND_GEOMETRY_PROVENANCE')
        if not sc:missing.append('ORIGINAL_SCENARIO_METADATA')
        if p1 is None:missing.append('FIRST_CONFIRMED_P1_TIMESTAMP')
        if grid_matches is False:missing.append('CAUSAL_ENTRY_REPLAY_WITH_NEW_POINT_GRID')
        # The supplied journals persist lifecycle changes, not complete depth,
        # per-update side medians/clock credit, exchange sequence or arrival time.
        missing.extend(['FULL_SYNCED_ORDERBOOK_AND_ALL_CANDIDATES','CONTINUOUS_STABLE_QUALIFICATION_WITH_ATR_PAUSES',
                        'ENTRY_PRICE_BOOK_FRESHNESS_AND_GENERATIONS','CURRENT_TRENDLN_CANDIDATE_SET_AND_SELECTION',
                        'COUNTERFACTUAL_OPEN_LIMIT_AND_BALANCE_PATH'])
        if phase is None:missing.append('CLOSED_CANDLE_LEVEL_PHASE_AT_ADMISSION')
        reason_list=list(dict.fromkeys(reasons));missing=list(dict.fromkeys(missing))
        category='B' if reason_list else 'C' if missing else 'A'
        tape_to_exit=covers(symbol,opened,end);tape48=covers(symbol,opened,opened+48*3600000 if opened else None)
        base={'key':t['key'],'id':r['id'],'signal_id':r['signal_id'],'symbol':symbol,'side':r.get('side'),'strategy_id':r.get('strategy_id','false_breakout'),
              'strategy_version':metadata.get('strategy_version') or sc.get('strategy_version') or 'NOT_SAVED',
              'entry_geometry':'ATR_FROZEN' if frozen_valid else 'FIXED_OR_UNRECORDED',
              'opened_at':stamp(r['opened_at']).isoformat(),'closed_at':stamp(r['closed_at']).isoformat(),
              'scenario_at':sc.get('created_at'),'p1_to_entry_seconds':age,'pending_to_entry_seconds':(opened-pending)/1000 if pending is not None else None,
              'category':category,'rejection_reasons':reason_list,'missing_checks':missing,'passed_scalar_checks':passed,'architecture_flags':flags,
              'frozen_atr_valid':frozen_valid,'frozen_atr_price':geometry.atr_price if frozen_valid else None,
              'entry_atr_reconstructed':entry_atr,'scenario_atr_reconstructed':scenario_atr,
              'current_point_grid_matches_saved':grid_matches,'raw_trade_tape_to_original_exit':tape_to_exit,'raw_trade_tape_48h':tape48,
              'phase_reconstructed':phase,
              'numeric_evidence':{'wall_notional':wall_notional,'current_min_wall_notional':float(p['min_wall_notional_usdt']),
                  'saved_wall_level_distance_bps':distance,'current_allowed_wall_level_distance_bps':allowed_distance,
                  'scenario_ATR_bps_used':current_atr_bps,'reference_ATR_bps':REFERENCE_PAIRS[symbol]['reference_atr_bps'],
                  'reference_known_after_utc':REFERENCE['reference_end_utc'],'physical_wall_age_seconds':physical_age},
              'post_last_reset':opened>=ms('2026-12-12T01:28:52.337839+00:00'),
              'atr_tape_candidate_to_exit':bool(frozen_valid and tape_to_exit),'atr_tape_candidate_48h':bool(frozen_valid and tape48),
              'eligible_for_current_entry_atr_replay':category=='A' and frozen_valid and tape48,
              'journal_events_matched':len(journals.get(r.get('wall_id'),[])),
              'primary_source':sources[t['primary_source']]['path'],'primary_locator':t['primary_locator'],'origins':t['origins'],'record_conflicts':t['conflicts']}
        results.append(base)
    pairs=[]
    for symbol in sorted(settings):
        rr=[r for r in results if r['symbol']==symbol];accepted=[r for r in rr if r['category']=='A']
        pairs.append({'symbol':symbol,'closed':len(rr),'A':len(accepted),'B':sum(r['category']=='B' for r in rr),'C':sum(r['category']=='C' for r in rr),
                      'archived_closed':sum(not r['post_last_reset'] for r in rr),'post_reset_closed':sum(r['post_last_reset'] for r in rr),
                      'A_LONG':sum(r['side']=='long' for r in accepted),'A_SHORT':sum(r['side']=='short' for r in accepted),
                      'start_utc':min((r['opened_at'] for r in rr),default=None),'end_utc':max((r['opened_at'] for r in rr),default=None),
                      'frozen_atr':sum(r['frozen_atr_valid'] for r in rr),'entry_atr_reconstructed':sum(bool(r['entry_atr_reconstructed']) for r in rr),
                      'scenario_atr_reconstructed':sum(bool(r['scenario_atr_reconstructed']) for r in rr),
                      'tape_to_exit':sum(r['raw_trade_tape_to_original_exit'] for r in rr),'tape_48h':sum(r['raw_trade_tape_48h'] for r in rr),
                      'conditional_frozen_tape_exit':sum(r['atr_tape_candidate_to_exit'] for r in rr),
                      'conditional_frozen_tape_48h':sum(r['atr_tape_candidate_48h'] for r in rr),
                      'eligible_ATR_replay':sum(r['eligible_for_current_entry_atr_replay'] for r in rr)})
    summary={'closed':len(results),'categories':dict(collections.Counter(r['category'] for r in results)),
             'archived_closed':sum(not r['post_last_reset'] for r in results),'post_reset_closed':sum(r['post_last_reset'] for r in results),
             'reconstructed_phases':sum(r['phase_reconstructed'] is not None for r in results),
             'reconstructed_phase_consistent':sum(bool(r['phase_reconstructed'] and r['phase_reconstructed']['partial_status_consistent']) for r in results),
             'reasons':dict(collections.Counter(x for r in results for x in r['rejection_reasons'])),
             'frozen_ATR':sum(r['frozen_atr_valid'] for r in results),'reconstructed_entry_ATR':sum(bool(r['entry_atr_reconstructed']) for r in results),
             'conditional_frozen_tape_exit':sum(r['atr_tape_candidate_to_exit'] for r in results),'conditional_frozen_tape_48h':sum(r['atr_tape_candidate_48h'] for r in results),
             'eligible_ATR_replay':sum(r['eligible_for_current_entry_atr_replay'] for r in results),
             'BTC_share_A':None,'current_snapshot':current['identity'],'current_code_head':current['git_head'],
             'source_records':len(trades),'versions':dict(collections.Counter(r['strategy_version'] for r in results)),
             'ohlc_conflicts':len(conflicts),'matched_journals':sum(r['journal_events_matched']>0 for r in results),
             'limitations':['No full historical depth/sequence/receive-time stream; journal events alone do not prove all current entry gates.',
                            'Fixed-bps vs current ATR changes the grid and signal set; geometry drift alone is not treated as a proved rejection.',
                            'TP/SL changes also alter position duration, available margin and future one-OPEN/global-OPEN eligibility.']}
    for name,value in [('classification.json',results),('pair_counts.json',pairs),('summary.json',summary),('tape_inventory.json',tapes),
                       ('candle_inventory.json',candle_sources),('journal_inventory.json',journal_sources),('journal_matches.json',journals),
                       ('eligible_trades.json',[r for r in results if r['category']=='A']),('conditional_replay_candidates.json',[r for r in results if r['atr_tape_candidate_to_exit']])]:
        (OUT/name).write_text(json.dumps(value,ensure_ascii=False,indent=2),encoding='utf-8')
    fields=['key','id','symbol','side','opened_at','closed_at','strategy_version','entry_geometry','category','rejection_reasons','missing_checks',
            'frozen_atr_price','current_point_grid_matches_saved','raw_trade_tape_to_original_exit','raw_trade_tape_48h','eligible_for_current_entry_atr_replay','primary_source','primary_locator']
    with (OUT/'classified_trades.csv').open('w',encoding='utf-8-sig',newline='') as f:
        writer=csv.DictWriter(f,fieldnames=fields,extrasaction='ignore');writer.writeheader()
        for r in results:writer.writerow({**r,'rejection_reasons':';'.join(r['rejection_reasons']),'missing_checks':';'.join(r['missing_checks'])})
    print(json.dumps(summary,ensure_ascii=True,indent=2));print(json.dumps(pairs,indent=2))

if __name__=='__main__':main()

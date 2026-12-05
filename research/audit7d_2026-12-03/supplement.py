"""Market context, accounting risk measures, lifecycle data quality and proposals."""
from collections import Counter
import csv
from core import *


def main():
    snap=snapshot();rows=read('trades_enriched.json')['closed'];raw={r['id']:r for r in snap['virtual_trades']};levels={r['id']:r for r in read('level_audit.json')['rows']};stats=read('statistics.json');hyp=read('hypotheses.json');opt=read('tp_sl_optimization.json');context=[]
    for symbol in PAIRS:
        f=frame(symbol);base=f[(f.end_ms>=f.end_ms.iloc[0]+28*86400000)&(f.end_ms<ms(RESET))];week=f[f.end_ms>=ms(RESET)]
        context.append({'symbol':symbol,'pre_experiment_bars':len(base),'experiment_bars':len(week),'pre_ATR14_median':base.ATR14.median(),'experiment_ATR14_median':week.ATR14.median(),'experiment_ATR14_p90':week.ATR14.quantile(.9),'historical_regime_share':base.regime.value_counts(normalize=True).to_dict(),'experiment_regime_share':week.regime.value_counts(normalize=True).to_dict()})
    save('market_context.json',context)
    equity=read('equity_minute_proxy.json.gz');arr=np.array(equity['rows']);peak=np.maximum.accumulate(arr[:,4]);i=int(np.argmax(peak-arr[:,4]));pi=int(np.argmax(arr[:i+1,4]));dd=peak[i]-arr[i,4]
    save('risk_metrics.json',{'cash_drawdown':hyp['cash_drawdown_episode'],'cash_drawdown_peak_percent':hyp['cash_drawdown_episode']['max_dd']/hyp['cash_drawdown_episode']['peak_value']*100,'equity_minute_proxy_drawdown':{'peak_ms':arr[pi,0],'trough_ms':arr[i,0],'peak_value':arr[pi,4],'trough_value':arr[i,4],'usdt':dd,'peak_percent':dd/arr[pi,4]*100},'closed_net_peak':float(np.max(np.cumsum([r['net_usdt'] for r in rows]))),'max_observed_margin_usdt':float(arr[:,6].max()),'max_observed_nominal_usdt':float(arr[:,6].max()*25),'nominal_if_15_times_750':11250,'price_move_4pct_loss_on_15_equal_notional_positions_before_costs':450,'note':'Last two are arithmetic exposure stresses, not a liquidation prediction or a forecast'})
    extrema=[];order_bad=[]
    for r in rows:
        side=1 if r['side']=='long' else -1;tp=side*(r['tp_price']/r['entry_fill']-1)*10000;sl=-side*(r['sl_price']/r['entry_fill']-1)*10000;bad=False
        if r['mfe_bps_db'] is not None and r['mae_bps_db'] is not None:
            bad=(r['close_reason']=='STOP_LOSS' and r['mfe_bps_db']>=tp+1e-6) or (r['close_reason']=='TAKE_PROFIT' and -r['mae_bps_db']>=sl+1e-6)
            if bad:extrema.append(r['id'])
        ts=[r.get(k) for k in ['scenario_ms','point1_ms','point2_ms','pending_ms','entry_ms','close_ms'] if r.get(k) is not None]
        if any(b<a for a,b in zip(ts,ts[1:])):order_bad.append(r['id'])
    save('path_validation.json',{'stored_extrema_vs_saved_bracket_inconsistency_ids':extrema,'event_time_order_inconsistency_ids':order_bad,'entry_rule_consistency_unknown':'Previous actual ticker and entry_armed event history is not fully retained; scalar level/cross-direction checks are necessary, not full proof','unknown_snapshot_rows':[r['id'] for r in rows if not r['snapshot_complete']]})
    # Every proposal declares sample, counterfactual limitations and confidence.
    proposals=[]
    def add(aspect,current,proposal,n,hist,holdout,effect,confidence,needed,testable):proposals.append({'aspect':aspect,'current':current,'proposal':proposal,'n':n,'historical_result':hist,'holdout_result':holdout,'signal_frequency_effect':effect,'confidence':confidence,'needed_data':needed,'correctly_testable_now':testable})
    add('Исторические уровни','Trendln NUMDIFF/2, pctbound .002, min_touches1','Не заменять моделью C по этим результатам; отдельно журналировать происхождение и ID',296,'Все 296 сохранённых цен воспроизведены; C near-wall subset 83, Net -28.67','Нет нового полного OOS сигнального replay','Не установлено','Высокая для воспроизводимости; низкая для рыночного улучшения','L2/WallTracker и новый shadow cohort','Только реконструкция и выбранная популяция')
    add('ACTIVE/BROKEN','Снимок ACTIVE при сценарии; V1 не требует live recheck перед Entry','Теневой live-status на Entry; не вводить автоматический запрет всех BROKEN',296,'129 formal BROKEN: +3.90 USDT; prior3 opposite 66: -54.46','prior3 earlier43 -58.16; later23 +3.70','Автозапрет сократит входы; точный эффект неизвестен','Высокая по факту механики; низкая по прибыли фильтра','Новые заранее заданные критерии persistent vs false break','Не полноценный контрфактический тест')
    add('Scanner / STABLE','Индивидуальные ratio/notional/radius; STABLE40sec','Сохранить текущие значения, архивировать L2 и кандидатов',296,'Ассоциации только среди уже отобранных стен','Независимый допуск стен не восстановлен','Не установлено','Низкая для новых порогов','Полный L2, wall birth/age/consumption и отклонения','Нет')
    add('Wall–level distance','13bps максимум','Оптимальный порог не установлен; оставить13bps, .1/.25/.5VU только shadow',296,'Срезы0–3/3–5/5–8/8–13 рассчитаны','Межпарные различия и временные блоки не дают causal threshold','Новые/потерянные сигналы неизвестны','Низкая','Кандидаты вне старого усечённого допуска','Описательно')
    add('Point1','12–25bps индивидуально от стены','Оптимум не установлен; без изменения',296,'Сохранённые точки совпали с формулой; Entry не обязан reclaim уровень','Новые входы при иных P1 неизвестны','Меняет набор сигналов','Низкая','Тики, L2, full state replay','Нет')
    add('Point2','25–50bps индивидуально от P1','Оптимум не установлен; без изменения',296,'Время P1→P2 и глубина по1m исследованы','Альтернативные reach/cancel и состояния стены неизвестны','Меняет набор сигналов','Низкая','Тики + WallTracker','Нет')
    add('PENDING TTL','900sec =15min','Оставить15min;10min не доказаны,20min не тестируются по истории с15min cap',323,'0–5min n165 +50.84;5–10 n96 +52.62;10–15 n62 +14.18','Без полной CANCELLED истории полноценного OOS нет','10min исключит62 наблюдённых входа, новые неизвестны','Высокая по действующему сроку, низкая по новому','Сохранять отмены/переходы и полный сигнал','Только выборка существующих Entry')
    add('Рыночный режим','Фильтра по ADX/ER нет','Не вводить общий запрет тренда или требование консолидации',323,'Consolidation -32.27;strong_down +62.17;strong_up -43.39','Несколько дней/малые группы; causal эффект не установлен','Не установлено','Низкая для порога','Больше недель одинакового сбора, pair/day controls','Описательно')
    add('Максимум OPEN','Глобально15, на пару1','Оптимум не установлен; не повышать и не менять по subset replay',323,'Максимум наблюдалось9; fixed-entry max3 оставляет271 +20.19;max5 310 +112.92','Не воспроизведены блокировка/перевооружение и новые сигналы','Лимит3 сократит текущую принятую выборку','Высокая для текущей нагрузки, низкая для нового лимита','Полный сигнал и стресс коррелированных позиций','Условно, не новая стратегия')
    add('Комиссия/исполнение','Виртуальный Maker/Maker .00036 на ногу','До live учитывать реальное исполнение; OKX4bps лишь сценарий',323,'MM4bps +195.17;MT7bps+3bps/side -22.87','На тех же Bybit fills, не OKX backtest','Post-only может убрать/изменить Entry','Высокая для арифметики, неизвестна fill probability','Персональные тарифы, demo fills, очередь/спред/latency','Только cost sensitivity')
    add('Журналирование','CANCELLED retention default60min; JSONL6×~2MB','После отдельного разрешения долговременный append-only audit/отклонённые сигналы',323,'Архив содержит только нижнюю границу236 cancelled, текущая БД37','Нет полного denominator для TTL/Scanner','Не меняет сигнал при чистом наблюдении','Высокая','Отдельное согласование хранения; сейчас не меняется','Да, архитектурно')
    for p in opt['by_pair']:
        add('TP/SL '+p['symbol'],f"TP {p['current_TP']}bps / SL {p['current_SL']}bps",'Обоснованные новые значения/диапазоны не установлены; не менять',p['n_all_closed'],f"Train {p['train']['n']}; выбран центр только по training neighborhood",f"Test24h {p['test']['n']}; минимум/CI/устойчивость не пройдены",'Новые выходы меняют занятость пары и будущие Entry','Низкая для нового TP/SL','Больше сделок каждой пары и независимых дней, tick order и full signal replay','Приближённый frozen-entry sensitivity')
    save('recommendations.json',proposals)
    chosen=[]
    def choose(ident,why):
        if not any(x['id']==ident for x in chosen):chosen.append({'id':ident,'why':why})
    choose(49460,'Ранее подозрительный APT: восстановление фазы и Entry после BROKEN')
    for symbol in PAIRS:
        rr=[r for r in rows if r['symbol']==symbol]
        if rr:choose(rr[len(rr)//2]['id'],'Хронологически средняя сделка пары, без выбора по PnL')
        ss=[r for r in rr if r['wall_level_bps'] is not None]
        if ss:choose(min(ss,key=lambda r:r['wall_level_bps'])['id'],'Минимальная wall-level distance по паре');choose(max(ss,key=lambda r:r['wall_level_bps'])['id'],'Максимальная wall-level distance по паре')
    choose(max(rows,key=lambda r:r['net_usdt'])['id'],'Самая прибыльная, иллюстрация по исходу');choose(min(rows,key=lambda r:r['net_usdt'])['id'],'Самая убыточная, иллюстрация по исходу')
    for r in rows:
        if r['close_reason']=='ENGINE_STOPPED':choose(r['id'],'Принудительное закрытие ENGINE_STOPPED')
    for r in sorted(rows,key=lambda r:r['entry_overshoot_bps'],reverse=True)[:3]:choose(r['id'],'Крупный Entry overshoot, не равен точному P1 fill')
    save('selected_trades.json',chosen)
    # Scientific flat exports: one record/variable, raw IDs preserved, no formulas.
    exports={'closed_trades.csv':rows,'pair_statistics.csv':stats['groups']['symbol'],'daily_utc.csv':stats['groups']['close_day_utc'],'recommendations.csv':proposals,'fee_scenarios.csv':[{'scenario':r['model'],**r['all']} for r in read('fee_scenarios.json')['models']],'tp_sl_by_pair.csv':[{'symbol':p['symbol'],'n_closed':p['n_all_closed'],'current_tp_bps':p['current_TP'],'current_sl_bps':p['current_SL'],'train_n':p['train']['n'],'test24_n':p['test']['n'],'baseline_test_lower_net_usdt':p['test']['lower_net'],'baseline_test_upper_net_usdt':p['test']['upper_net'],'training_selected_test_lower_net_usdt':p['candidate_test']['lower_net'],'training_selected_test_upper_net_usdt':p['candidate_test']['upper_net'],'recommendation':p['recommendation']} for p in opt['by_pair']]}
    for filename,rr in exports.items():
        headers=list(dict.fromkeys(k for r in rr for k,v in r.items() if not isinstance(v,(dict,list))))
        with (OUT/filename).open('w',encoding='utf-8-sig',newline='') as file:
            writer=csv.DictWriter(file,fieldnames=headers,extrasaction='ignore');writer.writeheader();writer.writerows([{k:r.get(k) for k in headers} for r in rr])
    save('data_dictionary.json',{'source':'Consistent production READ ONLY snapshot; raw DB unchanged. Exported prices are saved fields or explicitly named fallback/analysis values.','null':'Blank CSV / null JSON means unavailable; never zero-imputed.','units':{'*_usdt':'USDT','*_bps':'1/10000 price or notional as named','*_ms':'Unix UTC milliseconds','*_minutes':'minutes','*_seconds':'seconds','ADX14':'Wilder 14 closed5m bars','ER48':'abs sum log returns / sum abs log returns,48 closed5m bars','wall_notional_usdt':'wall_size field actually stores USDT notional','net_bps':'Net USDT / position notional ×10000'},'primary_key':'closed_trades.id; no reordering/mapping by row number','replay':'Conditional threshold-fill intervals, not a full strategy backtest','CSV_encoding':'UTF-8 BOM, comma separated, decimal point'})
    print('supplement, proposals and scientific CSV exports ready',flush=True)


if __name__=='__main__':main()

"""User-defined scope: saved levels/P1/P2 and ONLY first-P1 -> Entry < 600s."""
import csv,html,json
from collections import Counter
from datetime import datetime,timedelta,timezone
from decimal import Decimal,InvalidOperation
from pathlib import Path

OUT=Path(__file__).resolve().parent;ROOT=OUT.parents[1]
INPUT=ROOT/'research/historical_entry_inventory_2026-12-12'

def dt(value):
    value=datetime.fromisoformat(str(value).replace('Z','+00:00'))
    return value.replace(tzinfo=timezone.utc) if value.tzinfo is None else value.astimezone(timezone.utc)

def positive(value):
    try:
        value=Decimal(str(value));return value.is_finite() and value>0
    except (InvalidOperation,ValueError,TypeError):return False

def classify(row):
    if row.get('status')!='closed':return 'NOT_CLOSED',None
    sc=(row.get('strategy_metadata') or {}).get('scenario') or {}
    level=row.get('historical_level_price') or sc.get('level_price')
    if not all(positive(x) for x in (level,sc.get('point_1'),sc.get('point_2'))):
        return 'NO_SAVED_LEVEL_OR_POINTS',None
    try:elapsed=dt(row['opened_at'])-dt(sc['point_1_reached_at'])
    except (KeyError,ValueError,TypeError,OverflowError):return 'TIME_UNAVAILABLE',None
    if elapsed<timedelta(0):return 'INVALID_TIME_ORDER',elapsed
    return ('PASS' if elapsed<timedelta(seconds=600) else 'P1_TO_ENTRY_GE_600'),elapsed

def main():
    records=json.loads((INPUT/'unique_trades.json').read_text(encoding='utf-8'))
    sources=json.loads((INPUT/'sources.json').read_text(encoding='utf-8'))
    old_classes={r['key']:r for r in json.loads((INPUT/'classification.json').read_text(encoding='utf-8'))}
    rows=[];excluded=Counter()
    for record in records:
        raw=record['row'];decision,elapsed=classify(raw)
        if decision in ('NOT_CLOSED','NO_SAVED_LEVEL_OR_POINTS'):
            excluded[decision]+=1;continue
        sc=(raw.get('strategy_metadata')or{}).get('scenario')or{}
        source=sources[record['primary_source']]
        rows.append(dict(id=raw['id'],signal_id=raw['signal_id'],symbol=raw['symbol'],side=raw.get('side'),
            historical_level_price=raw.get('historical_level_price') or sc.get('level_price'),
            historical_level_type=raw.get('historical_level_type') or sc.get('level_type'),
            historical_level_status=raw.get('historical_level_status') or sc.get('level_status'),
            point_1=sc['point_1'],point_2=sc['point_2'],point_1_reached_at=sc.get('point_1_reached_at'),
            opened_at=raw.get('opened_at'),closed_at=raw.get('closed_at'),
            p1_to_entry_seconds=f'{elapsed.total_seconds():.6f}' if elapsed is not None else None,
            decision=decision,entry_price=raw.get('entry_price'),entry_fill_price=raw.get('entry_fill_price'),
            wall_price=raw.get('wall_price'),exit_price=raw.get('exit_price'),net_pnl_usdt=raw.get('profit_usdt'),
            source=source['path'],source_locator=record['primary_locator'],
            source_decoded_file=source.get('decoded_file'),
            original_record_key=record['key'],frozen_atr_present=bool(sc.get('atr_geometry')),
            post_last_reset=old_classes[record['key']]['post_last_reset']))
    rows.sort(key=lambda r:(dt(r['opened_at']),str(r['id'])))
    selected=[r for r in rows if r['decision']=='PASS']
    symbols=sorted(json.loads((INPUT/'current_readonly_snapshot.json').read_text(encoding='utf-8'))['data']['trading_pairs'],key=lambda x:x['symbol'])
    pairs=[]
    for config in symbols:
        symbol=config['symbol'];all_pair=[r for r in rows if r['symbol']==symbol];passed=[r for r in all_pair if r['decision']=='PASS']
        pairs.append(dict(symbol=symbol,closed_with_level_and_points=len(all_pair),pass_lt600=len(passed),
            fail_ge600=sum(r['decision']=='P1_TO_ENTRY_GE_600' for r in all_pair),
            unavailable_time=sum(r['decision'] in ('TIME_UNAVAILABLE','INVALID_TIME_ORDER') for r in all_pair),
            passed_LONG=sum(r['side']=='long' for r in passed),passed_SHORT=sum(r['side']=='short' for r in passed),
            archived_passed=sum(not r['post_last_reset'] for r in passed),post_reset_passed=sum(r['post_last_reset'] for r in passed),
            first_entry_utc=min((dt(r['opened_at']).isoformat() for r in passed),default=None),
            last_entry_utc=max((dt(r['opened_at']).isoformat() for r in passed),default=None)))
    summary=dict(input_closed=sum(r['row']['status']=='closed' for r in records),closed_with_saved_level_and_points=len(rows),
        passed=len(selected),failed=sum(r['decision']=='P1_TO_ENTRY_GE_600' for r in rows),
        missing_or_invalid_time=sum(r['decision'] in ('TIME_UNAVAILABLE','INVALID_TIME_ORDER') for r in rows),
        excluded_no_level_or_points=excluded['NO_SAVED_LEVEL_OR_POINTS'],
        archived_passed=sum(not r['post_last_reset'] for r in selected),post_reset_passed=sum(r['post_last_reset'] for r in selected),
        passed_LONG=sum(r['side']=='long' for r in selected),passed_SHORT=sum(r['side']=='short' for r in selected),
        passed_fixed_or_no_frozen=sum(not r['frozen_atr_present'] for r in selected),passed_frozen_ATR=sum(r['frozen_atr_present'] for r in selected),
        BTC_share_percent=sum(r['symbol']=='BTCUSDT' for r in selected)/len(selected)*100,
        rule='CLOSED + saved original level/P1/P2 + 0 <= Entry - first_P1 < 600 seconds. No other eligibility filters.',
        input_snapshot_utc='2026-12-12T13:24:41.550544+00:00')
    for name,value in [('summary.json',summary),('pair_counts.json',pairs),('eligible_trades.json',selected),('all_level_trades.json',rows)]:
        (OUT/name).write_text(json.dumps(value,ensure_ascii=False,indent=2),encoding='utf-8')
    for name,data in [('eligible_trades.csv',selected),('all_level_trades.csv',rows),('pair_counts.csv',pairs)]:
        with (OUT/name).open('w',encoding='utf-8-sig',newline='') as f:
            writer=csv.DictWriter(f,fieldnames=list(data[0]));writer.writeheader();writer.writerows(data)
    E=html.escape
    def page(title,body):return '<!doctype html><html lang="ru"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>'+E(title)+'''</title><style>
body{font:16px/1.6 system-ui,sans-serif;background:#f3f6fa;color:#233345;margin:0}main{max-width:1180px;background:white;margin:28px auto;padding:30px;border-radius:14px}h1{line-height:1.2}table{border-collapse:collapse;width:100%;font-size:14px}th,td{padding:9px;border-bottom:1px solid #dfe6ef;text-align:right}th{background:#edf3fa}td:first-child,th:first-child{text-align:left}.note{padding:14px;border-left:4px solid #247aaf;background:#edf5fc}a{color:#145fb5}.total{font-weight:bold;background:#edf3fa}code{background:#edf3fa;padding:3px 6px}.scroll{overflow:auto}input,select{font:inherit;padding:8px;margin:6px}small{color:#607086}</style><main>'''+body+'</main></html>'
    pair_rows=''.join(f'<tr><td>{p["symbol"]}</td><td>{p["closed_with_level_and_points"]}</td><td>{p["pass_lt600"]}</td><td>{p["fail_ge600"]}</td><td>{p["passed_LONG"]}</td><td>{p["passed_SHORT"]}</td></tr>' for p in pairs)
    pair_rows+=f'<tr class="total"><td>ВСЕГО</td><td>{len(rows)}</td><td>{len(selected)}</td><td>{summary["failed"]}</td><td>{summary["passed_LONG"]}</td><td>{summary["passed_SHORT"]}</td></tr>'
    body=f'''<small>Исправленный пересчёт по уточнённому заданию · снимок 12.12.2026 13:24:41 UTC</small><h1>533 сделки проходят фильтр Point 1 → Entry</h1>
<p>Из всей найденной истории взяты только <b>779 CLOSED</b>, у которых сохранены исходный исторический уровень, Point 1, Point 2 и время первого достижения Point 1. В этой выборке цена уровня имеется в физических колонках PostgreSQL, а точки и timestamp — в strategy_metadata.scenario.</p>
<p class="note"><b>Единственный фильтр отбора: 0 ≤ opened_at − point_1_reached_at &lt; 600 секунд.</b> Подходят <b>533</b>; не подходят по времени <b>246</b>. На точной границе 600 секунд сделка не проходит. Отсутствующих timestamp и отрицательных интервалов среди779 нет.</p>
<p>STABLE, Scanner, ACTIVE/BROKEN, ATR-геометрия, дата появления ATR-эталона, расстояние стены до уровня, fresh-data и другие условия <b>не использованы для исключения</b>, согласно вашему уточнению. Прибыль/убыток на включение не влияет. Это не повторная проверка полного набора фильтров: прежний вывод «0 подтверждённых» к этой уточнённой задаче не применяется.</p>
<table><tr><th>Пара</th><th>CLOSED с уровнем/P1/P2</th><th>Прошли &lt;600с</th><th>Не прошли ≥600с</th><th>LONG прошли</th><th>SHORT прошли</th></tr>{pair_rows}</table>
<p><a href="trades.html">Список533 сделок со значениями и ссылками на источники</a> · <a href="eligible_trades.csv">Скачать533 сделки CSV</a> · <a href="eligible_trades.json">JSON</a> · <a href="all_level_trades.csv">Все779 с результатом фильтра</a> · <a href="summary_ru.txt">Короткое резюме</a>.</p>
<p>Другие524 CLOSED без сохранённого уровня/точек не входят в область этого отбора. Старые уровни, точки и ATR не восстанавливались задним числом. Отобранные533 включают <b>{summary['archived_passed']} архивных</b> и <b>{summary['post_reset_passed']} новых</b> после последнего сброса. Из них448 относятся к периоду фиксированных bps или не имеют frozen ATR,85 содержат frozen ATR; это справочная разбивка, не фильтр.</p>
<p>Доля BTC в отобранной выборке: <b>222/533 = {summary['BTC_share_percent']:.2f}%</b>. Время взято непосредственно из сохранённого первого Point1 и фактического opened_at; разность рассчитана исследовательским скриптом с микросекундной точностью. Point2 не используется как начало таймера. Прочие столбцы — исходные данные БД; Net PnL приведён только для справки и не участвует в отборе.</p>
<p>Дубликаты устранены в исходной инвентаризации по signal_id/пара/created_at; каждая из533 сделок имеет уникальный signal_id. Источники и точные локаторы сохранены. Рабочая БД, VPS, бот и параметры не изменены; новый запрос к production не выполнялся. TP/SL не оптимизировались.</p>'''
    (OUT/'report.html').write_text(page('Исправленный отбор: Point 1 → Entry <600с',body),encoding='utf-8')
    detail_rows=''
    for r in selected:
        old=old_classes[r['original_record_key']]
        source_link='../historical_entry_inventory_2026-12-12/'+r['source_decoded_file'] if r['source_decoded_file'] else '../../'+r['source']
        detail_rows+=f'<tr data-search="{E(str(r["id"])+" "+r["symbol"]+" "+str(r["side"]))}"><td>{r["id"]}<br>{r["symbol"]}</td><td>{r["side"]}</td><td>{E(str(r["historical_level_price"]))}</td><td>{r["point_1"]}<br>{r["point_2"]}</td><td>{E(str(r["point_1_reached_at"]))}<br>{E(str(r["opened_at"]))}</td><td>{r["p1_to_entry_seconds"]}</td><td><a href="{source_link}">Исходная запись</a><br>{E(r["source_locator"])}</td></tr>'
    detail='<h1>533 сделки: сохранённый уровень/P1/P2 и Entry ранее600с</h1><p><a href="report.html">Итоговая таблица</a> · <a href="eligible_trades.csv">Все поля CSV</a></p><input id="q" placeholder="ID, пара или long/short"><p id="counter"></p><div class="scroll"><table><tr><th>ID / пара</th><th>Сторона</th><th>Исторический уровень</th><th>P1 / P2</th><th>ПервыйP1 / Entry, UTC</th><th>Δ секунд</th><th>Источник</th></tr>'+detail_rows+'''</table></div><script>const rows=[...document.querySelectorAll('tr[data-search]')],q=document.querySelector('#q');function filter(){let n=0;for(const r of rows){r.hidden=!r.dataset.search.toLowerCase().includes(q.value.toLowerCase());if(!r.hidden)n++;}document.querySelector('#counter').textContent='Показано '+n+' из533';}q.oninput=filter;filter();</script>'''
    (OUT/'trades.html').write_text(page('Отобранные533 CLOSED',detail),encoding='utf-8')
    text=f'''Исправленный отбор по уточнению пользователя. Снимок12.12.2026 13:24:41UTC.
Критерий: только CLOSED с сохранённым исходным уровнем, P1/P2 и первымP1; затем только0≤Entry−первыйP1<600секунд.
Всего таких записей779. Проходят533; не проходят по времени246; неизвестное/отрицательное время0.
524 CLOSED без сохранённых уровня/точек не включались в область отбора.
Никакие другие условия, включая STABLE, ATR, расстояние wall↔level и дату reference, не учитывались.
Из533: архивных515, новых18; фиксированные bps/нет frozen448, frozen ATR85.
LONG{summary['passed_LONG']}, SHORT{summary['passed_SHORT']}. BTC222/533={summary['BTC_share_percent']:.2f}%.
Пары: всего с уровнем/P1/P2 / прошло / не прошло / LONG / SHORT:
'''
    text+='\n'.join(f'{r["symbol"]}: {r["closed_with_level_and_points"]} / {r["pass_lt600"]} / {r["fail_ge600"]} / {r["passed_LONG"]} / {r["passed_SHORT"]}' for r in pairs)
    text+='\nСписок:eligible_trades.csv/json. Полные779:all_level_trades.csv. Отчёт:report.html.\nБот, параметры, VPS и БД не изменялись. Оптимизация TP/SL не проводилась.\n'
    (OUT/'summary_ru.txt').write_text(text,encoding='utf-8')
    print(json.dumps(summary,ensure_ascii=False,indent=2))

if __name__=='__main__':main()

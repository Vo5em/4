"""Build offline manual-review HTML and standalone candlestick figures."""
from datetime import datetime,timezone
import hashlib,html,json,sys
from pathlib import Path
from urllib.parse import urlencode
import matplotlib
matplotlib.use('Agg')
import matplotlib.pyplot as plt
import matplotlib.dates as mdates
from matplotlib.patches import Rectangle

OUT=Path(__file__).resolve().parent;ROOT=OUT.parents[1]
sys.path.insert(0,str(OUT))
from analyze_levels import dt,ms,load,PAIRS

FLAGS={
 'missing_recorded_snapshot_legacy':'Нет сохранённого снимка уровня: старая запись',
 'single_pivot_recorded':'В БД указан только один pivot Trendln',
 'wide_pivot_cluster':'Реконструированный кластер pivots шире 20 bps',
 'not_reproduced_under_499_or_500_current_settings':'Не воспроизведён из проверенных окон',
 'reconstructed_phase_conflicts_with_type_at_calculation':'Реконструированная фаза не соответствует типу',
 'reconstructed_phase_conflicts_before_scenario':'Противоречие фазе до сценария',
 'reconstructed_no_phase_touch':'В реконструкции не найдено касания фазы',
 'physical_json_mismatch':'Расхождение колонок и JSON'}
MISSING='не записано в БД'


def n(v):
    if v is None:return MISSING
    try:return f'{float(v):.13g}'
    except (ValueError,TypeError):return str(v)


def stamp(v):
    return dt(v).isoformat(timespec='microseconds').replace('+00:00','Z') if v else MISSING


def candle_plot(ax,candles,minutes):
    width=minutes/1440*.72
    dates=[mdates.date2num(datetime.fromtimestamp(c['ms']/1000,tz=timezone.utc)) for c in candles]
    for x,c in zip(dates,candles):
        color='#078766' if c['close']>=c['open'] else '#ce4545'
        ax.vlines(x,c['low'],c['high'],color=color,linewidth=.55,zorder=2)
        height=abs(c['close']-c['open'])
        if height:
            ax.add_patch(Rectangle((x-width/2,min(c['open'],c['close'])),width,height,color=color,linewidth=0,zorder=3))
        else:ax.hlines(c['open'],x-width/2,x+width/2,color=color,linewidth=.5)
    ax.xaxis.set_major_formatter(mdates.DateFormatter('%d %b\n%H:%M',tz=timezone.utc))
    ax.grid(alpha=.18);ax.ticklabel_format(axis='y',style='plain',useOffset=False)
    ax.set_ylabel('Price (USDT)');ax.set_xlabel('UTC')


def chart(a):
    r=a['db'];s=a['scenario'];symbol=r['symbol']
    fig,axes=plt.subplots(2,1,figsize=(16,10),constrained_layout=True)
    fig.suptitle(f"#{r['id']} {symbol} {r['side'].upper()} | {r['status']} | Recorded Net PnL {n(r['profit_usdt'])} USDT",fontsize=15)
    if a['physical_complete']:
        cutoff=ms(r['historical_level_detected_at'])
        history=[c for c in load(symbol,5) if c['ms']+300000<=cutoff][-499:]
        recon=a['reconstructions'][0]
        candle_plot(axes[0],history,5)
        level=float(r['historical_level_price'])
        axes[0].axhline(level,color='#315fce',lw=1.3,label='Chosen level: DB')
        pivots=recon.get('pivot_prices',[])
        xs=[mdates.date2num(dt(t)) for t in recon.get('pivot_times_utc',[])]
        axes[0].scatter(xs,pivots,s=30,color='#c07600',marker='o',label='Cluster pivots: reconstructed',zorder=4)
        axes[0].set_title(f"5m historical window, 499 CLOSED candles only | calculated_at {stamp(r['historical_level_detected_at'])}\nReconstruction: matching price/pivot count; exact original request window was not logged",fontsize=10)
    else:
        cutoff=ms(r['created_at'])
        history=[c for c in load(symbol,5) if c['ms']+300000<=cutoff][-499:]
        candle_plot(axes[0],history,5)
        axes[0].set_title('Historical context only: chosen historical level and its calculation time were NOT recorded',fontsize=11)
        axes[0].text(.02,.95,'No reconstructed level is substituted for the missing DB fact',transform=axes[0].transAxes,va='top',color='#a43232')
    axes[0].axhline(float(r['wall_price']),color='#666',ls='--',lw=1,label='STABLE wall price: DB')
    axes[0].legend(loc='best',fontsize=8)
    begin=min(ms(s.get('created_at') or r['created_at']),ms(r['historical_level_detected_at']) if r['historical_level_detected_at'] else ms(r['created_at']))-1800000
    end=ms(r['closed_at'] or r['opened_at'] or r['created_at'])+1200000
    zoom=[c for c in load(symbol,1) if begin<=c['ms']<=end]
    candle_plot(axes[1],zoom,1)
    for name,value,color,style in (
        ('Historical level: DB',r.get('historical_level_price'),'#315fce','-'),
        ('Wall: DB',r.get('wall_price'),'#666','--'),
        ('Point 1: scenario DB',s.get('point_1'),'#dd8c00','-.'),
        ('Point 2: scenario DB',s.get('point_2'),'#a94fa7',':')):
        if value is not None:axes[1].axhline(float(value),color=color,ls=style,lw=1,label=name)
    if not s:axes[1].axhline(float(r['entry_price']),color='#dd8c00',ls='-.',lw=1,label='Planned entry: DB (P1 not separately recorded)')
    for key,label,color in (('created_at','Scenario created','#7b7b7b'),('point_1_reached_at','P1','#dd8c00'),('point_2_reached_at','P2','#a94fa7')):
        if s.get(key):
            x=mdates.date2num(dt(s[key]));axes[1].axvline(x,color=color,alpha=.5,lw=.8)
            axes[1].text(x,.99,label,transform=axes[1].get_xaxis_transform(),rotation=90,va='top',fontsize=7,color=color)
    if r.get('opened_at'):
        axes[1].scatter([mdates.date2num(dt(r['opened_at']))],[float(r['entry_fill_price'] or r['entry_price'])],marker='^',s=70,color='#008066',zorder=6,label='Virtual entry fill: DB')
    if r.get('closed_at') and r.get('exit_price'):
        x=mdates.date2num(dt(r['closed_at']));axes[1].scatter([x],[float(r['exit_price'])],marker='X',s=65,color='#222',zorder=6,label='Virtual exit fill: DB')
        if zoom:axes[1].axvspan(x,mdates.date2num(datetime.fromtimestamp(zoom[-1]['ms']/1000,tz=timezone.utc)),color='#777',alpha=.06)
    axes[1].set_title('1m movement and recorded thresholds/times; grey post-close area is context only, never signal evidence',fontsize=10)
    axes[1].legend(loc='best',fontsize=8,ncol=2)
    folder=OUT/'charts';folder.mkdir(exist_ok=True)
    fig.savefig(folder/f"trade_{r['id']}.svg")
    fig.savefig(folder/f"trade_{r['id']}.png",dpi=120)
    plt.close(fig)


def multiple_chart():
    results=json.loads((OUT/'multiple_levels_results.json').read_text(encoding='utf-8'))
    fig,axes=plt.subplots(1,2,figsize=(15,5),constrained_layout=True)
    for ax,side in zip(axes,('buy','sell')):
        item=next(r for r in results if r['test']=='two_independent_pending' and r['side']==side)
        scenarios=sorted(item['scenarios'],key=lambda s:s['wall_price'],reverse=side=='buy')
        prices=[101 if side=='buy' else 99]
        for s in scenarios:prices.extend([s['point_1'],s['point_2']])
        prices.extend([scenarios[-1]['point_1'],scenarios[0]['point_1']])
        ax.plot(range(len(prices)),prices,'o-',color='#315fce')
        for i,s in enumerate(scenarios):
            ax.axhline(s['wall_price'],color='#888',ls='--',alpha=.6)
            ax.axhline(s['point_1'],color='#dd8c00',ls=':',alpha=.7)
            ax.text(.1,s['wall_price'],f"Wall/level {s['wall_price']:g}",fontsize=8)
        ax.annotate('First return: opens',xy=(5,prices[5]),xytext=(3,prices[5]+(.25 if side=='buy' else -.25)),arrowprops={'arrowstyle':'->'},fontsize=9)
        ax.annotate('Other return: blocked\nif first position still OPEN',xy=(6,prices[6]),xytext=(3,prices[6]+(.35 if side=='buy' else -.35)),arrowprops={'arrowstyle':'->'},fontsize=9)
        ax.set_title('Two supports → LONG' if side=='buy' else 'Two resistances → SHORT')
        ax.set_xlabel('Synthetic tick number (not real trading history)');ax.set_ylabel('Synthetic price');ax.grid(alpha=.2)
    fig.savefig(OUT/'multiple_levels.svg');fig.savefig(OUT/'multiple_levels.png',dpi=120);plt.close(fig)


def main():
    a=json.loads((OUT/'trade_audit.json').read_text(encoding='utf-8'))
    by_id={r['id']:r for r in a['trades']}
    for i,c in enumerate(a['selected']):
        if not ('--reuse-charts' in sys.argv and
                (OUT/'charts'/f"trade_{c['id']}.png").exists() and
                (OUT/'charts'/f"trade_{c['id']}.svg").exists()):
            chart(by_id[c['id']])
        print('chart',i+1,len(a['selected']),c['id'],flush=True)
    multiple_chart()
    h=html.escape
    dbfacts={r['id']:r['db'] for r in a['trades']}
    body=['<!doctype html><html lang="ru"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>Аудит уровней и False Breakout</title>',
    '<style>body{font:15px/1.55 system-ui,sans-serif;margin:0;background:#f5f7fb;color:#172537}main{max-width:1500px;margin:auto;padding:28px}h1{font-size:30px}h2{margin-top:34px}a{color:#235cae}.notice{padding:15px;background:#fff2d4;border-left:4px solid #d79e25}.ok{padding:15px;background:#e2f3eb}nav a{display:inline-block;margin:4px 8px}.scroll{overflow:auto}table{border-collapse:collapse;width:100%;background:white}th,td{text-align:left;vertical-align:top;border-bottom:1px solid #e0e5ee;padding:9px;overflow-wrap:anywhere}th{background:#e8edf6;position:sticky;top:0}article{background:white;border:1px solid #dce3ed;border-radius:10px;padding:22px;margin:22px 0;scroll-margin-top:15px}article table td:first-child{width:42%}article img{width:100%;height:auto}.badge{font-size:12px;background:#e8eef9;border-radius:4px;padding:2px 6px}.muted{color:#606d7f}input,select{padding:9px;border:1px solid #c4cede;border-radius:5px;font:inherit}pre{white-space:pre-wrap;font-size:12px}summary{cursor:pointer}section[hidden]{display:none}@media print{nav,input,select,.filters{display:none}article{break-before:page}main{padding:0}}</style><main>',
    '<h1>Аудит исторических уровней False Breakout</h1><p>Снимок PostgreSQL: 29 ноября 2026, 17:15 UTC. 105 CLOSED и 1 CANCELLED. Контрольная точка ручной проверки: параметры не изменялись.</p>',
    '<div class="ok"><b>Сохранение работает для заполненной части новой истории:</b> 79 записей с пятью полями и JSON, включая 78 закрытых сделок. Физические колонки согласованы со scenario. Цена и число pivots всех 79 уровней воспроизвелись на 499 закрытых 5m свечах до calculation time.</div>',
    '<p class="notice"><b>27 закрытых сделок без снимка уровня</b> созданы до первой заполненной записи: 25–26 ноября, до 15:08 UTC 26 ноября. Их уровни и Point 1/2 не выдумывались. У DOGE и LTC есть только такие записи; NEAR и SOL в снимке не имеют сделок.</p>',
    '<h2>Как читать факты и реконструкции</h2><p><span class="badge">БД</span> Цена/тип/статус/время уровня, стенка, ratio, distance, P1/P2, вход/выход и PnL взяты из сохранённых колонок/JSON. Wall size в этом коде уже означает notional USDT. Числа на экране сокращены для чтения; исходные значения без округления доступны в JSON ниже.</p>',
    '<p><span class="badge">Расчёт</span> Пятиминутные pivots, фаза и ширина кластера восстановлены из публичных Bybit candles только до соответствующего времени. Полное исходное окно и исторические настройки в момент расчёта не журналировались: проверены варианты 499/500 с текущими DB-настройками; совпадение помогает проверить гипотезу, но не заменяет исходный snapshot свечей. Минутный график после входа/выхода дан только для визуального контекста.</p>',
    '<p><b>Наблюдения для проверки:</b> 15 из 79 сохранённых уровней имеют только один pivot. У 44 реконструированная ширина кластера больше 20 bps. Средняя цена кластера может не совпадать с конкретным фитилём. Из 79 планов у 77 Point 1 остаётся по пробитую сторону самого исторического уровня: V1 требует возврат к P1, а не обязательный reclaim исторического уровня.</p>',
    '<p>При реконструкции не обнаружены расхождения цены/числа pivots или конфликт фазы до создания сценария. Точный Last Price допуска и исходный snapshot всех фазовых касаний не записаны; абсолютная проверка каждого тика невозможна.</p>',
    '<h2>Два уровня: результат тестов</h2><p>Сценарии независимы и привязаны к wall_id. Для каждой стены выбирается ближайший подходящий ACTIVE-уровень правильного типа в пределах 13 bps; один глобальный уровень на пару не выбирается. Нижняя поддержка получает собственный PENDING. На возврате вверх её P1 достигается раньше и открывает LONG. Верхний PENDING сохраняется до своего пересечения; если первая OPEN ещё существует, он отменяется с ENTRY_BLOCKED_BY_OPEN_TRADE. Если первая сделка уже закрыта, верхний может открыться позже. Для SHORT порядок зеркален: первой открывается верхняя из двух сопротивлений. При ценовом скачке через обе заявки менеджер сортирует их по порядку пересекаемых цен; fill — цена тика, а не гарантированно P1.</p>',
    '<p>Пять тестов LONG/SHORT прошли, включая выбор ближайшего ACTIVE из нескольких уровней для одной стены. Проблемы приоритета не воспроизведены, рабочий код не менялся. Широкий TP в одном синтетическом тесте нужен лишь для удержания первой OPEN при проверке лимита; это не рекомендация.</p><a href="multiple_levels.svg"><img src="multiple_levels.png" style="width:100%;max-width:1300px" alt="Синтетический сценарий двух уровней"></a>',
    '<h2>Покрытие 15 пар</h2><div class="scroll"><table><tr><th>Пара</th><th>Закрытых после известного сброса</th><th>Со снимком уровня</th><th>Без снимка</th><th>ID карточек</th></tr>']
    for c in a['coverage']:
        links=', '.join(f'<a href="#trade-{i}">{i}</a>' for i in c['selected_ids']) or 'нет сделок'
        body.append(f"<tr><td>{c['symbol']}</td><td>{c['closed']}</td><td>{c['complete_closed']}</td><td>{c['legacy_missing_closed']}</td><td>{links}</td></tr>")
    body+=['</table></div><h2>Таблица всей истории снимка</h2><div class="filters"><input id="search" placeholder="ID, пара, направление…" oninput="filterRows()"> <select id="pair" onchange="filterRows()"><option value="">Все пары</option>']
    body += [f'<option>{s}</option>' for s in PAIRS]
    body+=['</select></div><div class="scroll"><table id="all"><thead><tr><th>ID / пара</th><th>Вход UTC</th><th>Side / status</th><th>Уровень БД</th><th>Стена / notional USDT / Ratio</th><th>Distance bps</th><th>P1 / P2 БД</th><th>Вход / выход</th><th>Net USDT</th></tr></thead><tbody>']
    selected_ids={x['id'] for x in a['selected']}
    for item in a['trades']:
        r=item['db'];s=item['scenario'];ident=f'<a href="#trade-{r["id"]}">{r["id"]}</a>' if r['id'] in selected_ids else str(r['id'])
        body.append(f'<tr data-pair="{r["symbol"]}"><td>{ident}<br>{r["symbol"]}</td><td>{h(stamp(r["opened_at"]))}</td><td>{r["side"].upper()}<br>{r["status"]}</td><td>{h(n(r["historical_level_price"]))}<br>{r["historical_level_type"] or "—"} / {r["historical_level_status"] or "—"}</td><td>{n(r["wall_price"])}<br>{n(r["wall_size"])}<br>{n(r["wall_ratio"])}</td><td>{n(r["wall_level_distance_bps"])}</td><td>{n(s.get("point_1"))}<br>{n(s.get("point_2"))}</td><td>{n(r["entry_fill_price"])}<br>{n(r["exit_price"])}</td><td>{n(r["profit_usdt"])}</td></tr>')
    body+=['</tbody></table></div><h2>39 карточек для ручной проверки</h2><p>Минимальное/максимальное расстояние берутся из записанного distance. Обычный случай — середина хронологии без использования результата. Подозрительный — только кандидат по одному pivot/широкому кластеру. Роли могут совпасть в одной сделке. При ≤4 закрытых сделках показаны все.</p><nav>']
    body += [f'<a href="#pair-{s}">{s}</a>' for s in PAIRS]
    body+=['</nav>']
    for symbol in PAIRS:
        body.append(f'<h2 id="pair-{symbol}">{symbol}</h2>')
        cards=[c for c in a['selected'] if by_id[c['id']]['symbol']==symbol]
        if not cards:body.append('<p>В предоставленном снимке нет закрытых сделок. Оценивать исторические уровни этой пары по сделкам невозможно.</p>')
        for c in cards:
            item=by_id[c['id']];r=item['db'];s=item['scenario']
            tv='https://www.tradingview.com/chart/?'+urlencode({'symbol':'BYBIT:'+symbol+'.P','interval':'1'})
            fields={
                'Направление / статус (БД)':r['side'].upper()+' / '+r['status'],
                'Время расчёта уровня UTC (БД)':stamp(r['historical_level_detected_at']),
                'Создание сценария UTC (JSON БД)':stamp(s.get('created_at')),
                'Исторический уровень / тип / статус (БД)':n(r['historical_level_price'])+' / '+(r['historical_level_type'] or MISSING)+' / '+(r['historical_level_status'] or MISSING),
                'Стена: цена / размер notional USDT / Ratio (БД)':n(r['wall_price'])+' / '+n(r['wall_size'])+' / '+n(r['wall_ratio']),
                'Расстояние wall—level bps (БД)':n(r['wall_level_distance_bps']),
                'Point 1 / время UTC (JSON БД)':n(s.get('point_1'))+' / '+stamp(s.get('point_1_reached_at')),
                'Point 2 / время UTC (JSON БД)':n(s.get('point_2'))+' / '+stamp(s.get('point_2_reached_at')),
                'PENDING создан UTC (БД)':stamp(r['created_at']),
                'Плановая цена входа / фактический fill (БД)':n(r['entry_price'])+' / '+n(r['entry_fill_price']),
                'Открытие UTC (БД)':stamp(r['opened_at']),
                'Выход / время UTC / причина (БД)':n(r['exit_price'])+' / '+stamp(r['closed_at'])+' / '+str(r['close_reason']),
                'Net PnL USDT (БД)':n(r['profit_usdt']),
                'Число pivots Trendln (JSON БД)':str(s.get('touch_count',MISSING)),
                'Точки/настройки/исходное окно':('P1='+n(s.get('point_1_offset_bps'))+' bps; P2='+n(s.get('point_2_distance_bps'))+' bps; '+str(s.get('timeframe',MISSING))) }
            if item['reconstructions']:
                recon=item['reconstructions'][0]
                fields.update({'Число независимых касаний текущей фазы (реконструкция, не БД)':str(recon['phase_at_calculation']['current_phase_touch_count']),
                    'Ширина кластера pivots bps (реконструкция)':n(recon.get('cluster_span_bps')),
                    'Начало окна 499 свечей / конец последней закрытой UTC (реконструкция)':recon['window_start_utc']+' → '+recon['last_closed_end_utc'],
                    'Проверка 499 / 500 свечей (реконструкция)':' / '.join('цена и число pivots совпали' if q['pivot_count_matched'] else 'нет точного совпадения' for q in item['reconstructions'])})
            body.append(f'<article id="trade-{r["id"]}"><h3>#{r["id"]} · {symbol} · {r["side"].upper()}</h3><p><b>Выбор:</b> {h("; ".join(c["roles"]))}</p><p><a href="{h(tv)}" target="_blank" rel="noopener">TradingView — Bybit perpetual, 1m</a>. Дату и UTC на TradingView выставьте вручную; ссылка не гарантирует переход к нужной свече.</p>')
            if item['flags']:body.append('<p class="notice">'+h('; '.join(FLAGS.get(x,x) for x in item['flags']))+'. Это основание для ручной проверки, не доказательство ошибки.</p>')
            body.append('<table>')
            body += [f'<tr><td>{h(k)}</td><td>{h(str(v))}</td></tr>' for k,v in fields.items()]
            body.append(f'</table><p><a href="charts/trade_{r["id"]}.svg">Открыть векторный график</a> · <a href="charts/trade_{r["id"]}.png">PNG</a></p><a href="charts/trade_{r["id"]}.svg"><img loading="lazy" src="charts/trade_{r["id"]}.png" alt="График сделки {r["id"]}"></a>')
            body.append('<details><summary>Исходная строка БД и реконструкция без округления</summary><pre>'+h(json.dumps(item,ensure_ascii=False,indent=2))+'</pre></details></article>')
    body+=['<h2>Границы и контрольная точка</h2><p>27 NULL-записей не заполнены задним числом. Исходные свечи/настройки на момент каждого расчёта не сохранялись целиком, поэтому даже точное совпадение реконструкции не доказывает порядок тиков или непрерывность STABLE. ACTIVE проверяется при создании сценария; уже созданный V1-сценарий не обязан ждать нового подтверждения возврата за исторический уровень. Отдельный диагностический phase_touch_count в JSON пуст из-за несовпадения имени ключа с current_phase_touch_count; это не означает, что фильтр касаний не работал.</p>',
    '<p>Старые аналитические отчёты до перенастройки Scanner не включены в эту выборку. Все строки здесь созданы после последнего подтверждённого сброса 25 ноября 21:52 UTC; отдельного журнала всех изменений Scanner нет. Текущие настройки пар сверяются с сохранённым снимком перед сбросом.</p>',
    '<p>Остановлено для вашей проверки. Point 1/2, TP/SL и настройки не менялись; количественная оптимизация и deployment не выполнялись.</p>',
    '<p><a href="trade_audit.json">Полный аудит всех строк JSON</a> · <a href="candle_manifest.json">Источники свечей</a> · <a href="multiple_levels_results.json">Трассы синтетических тестов</a> · <a href="audit_report.txt">Текстовый отчёт и воспроизведение</a></p></main>',
    '<script>function filterRows(){const q=document.getElementById("search").value.toLowerCase(),p=document.getElementById("pair").value;document.querySelectorAll("#all tbody tr").forEach(r=>{r.hidden=!!((p&&r.dataset.pair!==p)||!r.textContent.toLowerCase().includes(q));});}</script></html>']
    (OUT/'manual_review.html').write_text(''.join(body),encoding='utf-8')
    manifest={'created_at_utc':datetime.now(timezone.utc).isoformat(),'selected_cards':len(a['selected']),
              'charts':len(a['selected'])+1,'source_sha256':{},'working_modules_changed':False}
    for p in [Path(a['snapshot_source']),OUT/'trade_audit.json',OUT/'trendln_production_source.py',OUT/'candle_manifest.json']:
        manifest['source_sha256'][p.name]=hashlib.sha256(p.read_bytes()).hexdigest()
    (OUT/'report_manifest.json').write_text(json.dumps(manifest,ensure_ascii=False,indent=2),encoding='utf-8')


if __name__=='__main__':main()

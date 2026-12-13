"""Render the frozen research outputs; does not access production services."""
import csv, json, html, hashlib
from pathlib import Path
import matplotlib
matplotlib.use('Agg')
import matplotlib.pyplot as plt
import numpy as np

OUT=Path(__file__).resolve().parent
def read(name):return json.loads((OUT/name).read_text(encoding='utf-8-sig'))
def fmt(x):return '—' if x is None else f'{x:,.2f}'.replace(',',' ')
def table(headers, rows):
    return '<div class="scroll"><table><thead><tr>'+''.join('<th>'+html.escape(str(v))+'</th>' for v in headers)+'</tr></thead><tbody>'+''.join('<tr>'+''.join('<td>'+html.escape(str(v))+'</td>' for v in r)+'</tr>' for r in rows)+'</tbody></table></div>'
def main():
    data=read('results.json');s=data['summary'];p=read('pair_configuration.json');d=read('diagnostics.json');v=read('primary_validation.json')
    c=s['portfolio_current'];b=s['portfolio_full_fit'];pv=v['same_known_forward'];pc=v['same_known_current']
    fig,ax=plt.subplots(figsize=(12,6));y=np.arange(15)
    ax.barh(y-.19,[r['current_net_lower'] for r in p],.38,label='Current coefficients')
    ax.barh(y+.19,[r['optimized_net_lower'] for r in p],.38,label='Historical full-sample maximum')
    ax.set_yticks(y,[r['symbol'].replace('USDT','') for r in p]);ax.invert_yaxis();ax.axvline(0,color='gray',lw=.8)
    ax.set_xlabel('Net USDT / fixed historical Entries / fees 7.2 bps');ax.legend();fig.tight_layout()
    fig.savefig(OUT/'pair_net.png',dpi=150);fig.savefig(OUT/'pair_net.svg');plt.close(fig)
    rows=list(csv.DictReader((OUT/'trade_outcomes.csv').open(encoding='utf-8-sig')))
    fig,ax=plt.subplots(figsize=(12,4))
    for model,label in [('current','Current lower bound'),('optimized','Full-sample fit')]:
        rr=sorted([r for r in rows if r['model']==model],key=lambda r:(r['opened_at'],int(r['id'])))
        ax.plot(np.arange(1,len(rr)+1),np.cumsum([float(r['net_lower']) for r in rr]),label=label)
    ax.set(xlabel='Trade sequence ordered by Entry',ylabel='Cumulative Net USDT (not wallet equity)');ax.legend();fig.tight_layout()
    fig.savefig(OUT/'cumulative.png',dpi=150);fig.savefig(OUT/'cumulative.svg');plt.close(fig)
    main_rows=[]
    for r in p:
        main_rows.append([r['symbol'],f"{r['selected_n']}/{r['replay_n']}",f"{r['current_k_tp']:g} / {r['current_k_sl']:g}",f"{r['k_tp']:g} / {r['k_sl']:g}",fmt(r['current_net_lower']),fmt(r['optimized_net_lower']),fmt(r['gain_conservative_vs_current_upper']),f"{r['wins']}/{r['losses']}",f"{100*r['win_rate']:.1f}%",fmt(r['mean_net_usdt']),fmt(r['max_drawdown_entry_order_usdt'])])
    validation=[]
    for r in sorted(v['pairs'],key=lambda x:next(i for i,t in enumerate(p) if t['symbol']==x['symbol'])):
        validation.append([r['symbol'],r['training_n'],r['purged_n'],f"{r['known_n']}/{r['holdout_n']}", ' / '.join(f'{a:g}' for a in r['training_config']) if r['training_config'] else 'Не подбирались',fmt(r['current_same_known_net_lower']),fmt(r['trained_known_net'])])
    stability=[]
    for r in p:
        raw=next(x for x in data['pairs'] if x['symbol']==r['symbol'])
        stability.append([r['symbol'],fmt(r['neighbor_10pct_min_net']),fmt(r['neighbor_10pct_max_net']),fmt(raw['remove_best_trade']['metrics']['lower']['net']),fmt(r['max_tick_rounded_SL_net_loss_usdt']), 'Малая выборка' if r['small_sample_warning'] else 'Ограниченная история', 'Граница сетки' if r['coarse_boundary'] else ''])
    sa=d['scenario_ATR_same_known'];prints=d['print_fill_controls']
    summary=f'''Исследование 533 сделок, 15 пар. Исключено: 0. Комиссия 7,2 bps.
Текущие коэффициенты: {fmt(c['lower']['net'])}…{fmt(c['upper']['net'])} USDT.
Исторический максимум на расширенной сетке: {fmt(b['lower']['net'])} USDT.
Первичная хронологическая проверка: {fmt(pv['lower']['net'])} USDT на {pv['n']} завершившихся из {v['holdout']['n']}; ещё {v['holdout']['unknown']} исходов неизвестны.
Текущие коэффициенты на тех же известных проверочных сделках: {fmt(pc['lower']['net'])}…{fmt(pc['upper']['net'])} USDT.
Полноценный replay сигналов и портфельных ограничений не выполнялся. Новые коэффициенты не применялись.
'''
    (OUT/'summary_ru.txt').write_text(summary,encoding='utf-8')
    doc=f'''<!doctype html><html lang="ru"><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1"><title>ATR TP/SL — 533 сделки</title>
<style>body{{font:16px/1.6 system-ui,sans-serif;color:#142738;background:#f4f7fa;margin:auto;max-width:1450px;padding:32px}}h1,h2{{line-height:1.2}}h2{{margin-top:42px}}.card{{background:white;padding:24px;border-radius:12px;margin:20px 0}}.warn{{background:#fff0db;border-left:5px solid #bf6500;padding:20px}}table{{border-collapse:collapse;width:100%;font-size:14px;background:white}}th,td{{padding:10px;border-bottom:1px solid #dfe6ed;text-align:right;white-space:nowrap}}th:first-child,td:first-child{{text-align:left}}th{{background:#dfeaf2}}.scroll{{overflow-x:auto}}img{{width:100%;max-width:1250px}}code{{background:#e5edf3;padding:3px}}a{{color:#075b9c}}small{{color:#526779}}</style>
<h1>Повторная оптимизация ATR TP/SL: 533 сделки</h1><p>12 декабря 2026 · исследовательская модель · 15 пар · Maker/Maker 7,2 bps · данные до 14:08 UTC / 17:08 МСК</p>
<div class="card"><strong>Максимум внутри исследованной сетки: +{fmt(b['lower']['net'])} USDT.</strong><p>Текущие коэффициенты при таком же пересчёте: {fmt(c['lower']['net'])}…{fmt(c['upper']['net'])} USDT. Все 533 входа сохранены. Для оптимума все 533 исхода установлены, неопределённых по очередности — 0. При текущих коэффициентах два исхода имеют диапазон.</p></div>
<div class="warn"><strong>Исторический максимум не подтвердился на поздней части.</strong> Первичная проверка с заранее заданной областью поиска дала {fmt(pv['lower']['net'])} USDT на {pv['n']} известных исходах из {v['holdout']['n']}; ещё {v['holdout']['unknown']} неизвестны. Текущие коэффициенты на тех же {pc['n']} входах: {fmt(pc['lower']['net'])}…{fmt(pc['upper']['net'])} USDT. Оснований ожидать исторические +3 684 USDT в будущей торговле нет.</div>
<h2>Главная таблица: исторический максимум по каждой паре</h2><p>TP/SL — независимые множители ATR. Net и Δ — USDT после обеих комиссий. Δ рассчитано относительно верхней границы текущего Net. DD — максимальная просадка суммы результатов в порядке Entry, без учёта плавающего убытка. Исходная/пригодная выборка указана как N/N.</p>
{table(['Пара','N/replay','Текущие TP/SL','Подобранные TP/SL','Текущий Net, ниж.','Макс. Net','Δ, консерват.','Победы/поражения','Win Rate','Средний Net','DD по Entry'],main_rows)}
<img src="pair_net.png" alt="Сравнение Net всех 15 пар"><img src="cumulative.png" alt="Накопленный Net в последовательности входов">
<p>Общий оптимум: {b['lower']['wins']} побед / {b['lower']['losses']} поражений; Win Rate {100*b['lower']['WR']:.2f}%; средний Net {fmt(b['lower']['mean_net'])}; Profit Factor {b['lower']['PF']:.2f}; DD по Entry {fmt(b['lower']['drawdown_entry_order'])} USDT. Текущий DD по Entry {fmt(c['lower']['drawdown_entry_order'])} USDT. Это последовательность результатов, а не просадка реально исполнимого счёта.</p>
<h2>Выборка и ATR без будущих данных</h2><p>Использован неизменный список 533 CLOSED: 515 архивных и 18 новых, из 779 сделок с сохранёнными уровнем и Point 1/2. Единственное дополнительное условие отбора уже выполнено: 0 ≤ Entry − первый Point 1 &lt; 600 секунд. Фильтры актуальной геометрии, удалённости стены, результата или старого TP/SL не добавлялись.</p>
<p>Для 85 сделок взят сохранённый сценарный frozen ATR. Для 448 восстановлен ATR(14) RMA на момент Entry по последним 499 закрытым пятиминутным свечам, с минимумом 250 непрерывных свечей и проверкой OHLC. Последняя свеча закрывается не позже Entry. Исключённых из replay — <strong>0</strong>; файл excluded_trades.csv содержит только заголовок. Реконструкция соответствует текущей формуле, но не доказывает побитовое совпадение с отсутствующим старым снимком.</p>
<p>Действующий бот фиксирует ATR при создании сценария; для 448 Entry-реконструкций момент фиксации иной. Контроль без повторного подбора с реконструкцией на момент сценария: {sa['n']} известных исходов; Net {fmt(sa['scenario_time_ATR_no_refit']['lower']['net'])} USDT против {fmt(sa['main_optimized']['lower']['net'])} на тех же {sa['n']} сделках основной модели. Два исхода остались неизвестны и не объявлялись нулевыми.</p>
<h2>Исполнение, комиссии и источник цены</h2><p>Номинал каждой позиции 750 USDT, ставка 30 USDT, плечо 25. Дополнительно умножать PnL на плечо нельзя. TP/SL рассчитаны от фактического Entry; расстояние = k × frozen ATR_price; Decimal и существующее наружное округление до tick size. Для LONG TP вверх, SL вниз; для SHORT наоборот.</p>
<p><code>gross = 750 × (Exit / Entry − 1) × direction</code><br><code>fees = 750 × 0.00036 + 750 × Exit / Entry × 0.00036</code><br><code>Net = gross − fees</code>. Ставки 4 bps нигде в расчёте нет. Сумма двух комиссий — номинальные 7,2 bps; абсолютная комиссия выхода зависит от цены.</p>
<p>Проверено 182 полных суточных публичных архива Bybit, 135 184 647 принтов, 4 821 286 661 байт сжатых архивов. Контроль gzip CRC, SHA256, порядка времени, цен. На текущие сутки 12 архивов ещё недоступны (404): используются закрытые минутные свечи. Всего 277 712 минутных свечей без пробелов и конфликтов; 495 траекторий полностью на принтах, 38 смешанных. Сжатые рекорды максимумов/минимумов сохраняют первое достижение любого фиксированного барьера.</p>
<p>Основная модель сохраняет методику исследования 65 сделок: идеальное исполнение по округлённой цене первого достигнутого TP/SL. Публичные принты — проверяемый прокси LastPrice, но не сохранённая последовательность принятых ботом ticker-событий и не доказательство исполнения maker-очереди. Случаи касания обоих барьеров в одном неразрешимом интервале учитываются нижней/верхней границей; автоматически прибыльный исход не выбирается. Для неполной начальной минуты не используется произвольный порядок её экстремумов.</p>
<p>Контроль исполнения по первому наблюдённому принту на совпадающей подвыборке: текущие {prints['current']['matched_n']} исходов, идеальный Net {fmt(prints['current']['ideal_matched_net'])}, по принту {fmt(prints['current']['first_public_print_matched_net'])}; оптимальные {prints['optimized']['matched_n']} исхода, {fmt(prints['optimized']['ideal_matched_net'])} и {fmt(prints['optimized']['first_public_print_matched_net'])} USDT. Funding, spread, очередь и market impact неизвестны. Дополнительный условный расход 1 bp на сторону уменьшает полный Net на 79,95 USDT.</p>
<p>Горизонт исследования — 48 часов, ограниченный доступными данными на 12.12 14:08 UTC. Это ограничение прежнего исследования, а не таймаут OPEN в боте. Принудительного закрытия в конце нет; незакрытые исходы не получают прибыль или ноль. Конфигурация с хотя бы одним неизвестным исходом не допускается к полному историческому максимуму. Исходные Exit/Net используются только для проверки бухгалтерии: 533 совпадения, ошибок 0; их сумма −28,73 USDT не является результатом новых TP/SL.</p>
<h2>Хронологическая проверка</h2><p>Для каждой пары первые 70% — кандидаты обучения, последние 30% — поздняя часть. Из обучения удалены входы, чей полный 48-часовой горизонт пересекает начало поздней части. Коэффициенты выбираются только на оставшемся обучении. Нужно минимум 3 обучающих и 3 поздних сделки: DOGE и LTC не получают отдельного проверочного подбора; у каждой только 2 поздние сделки.</p>
<p>Первичная область поиска, зафиксированная до первого расчёта: 0,05…8 плюс локальное уточнение. Таблица ниже относится именно к ней. Сравнение Net — на одинаковых известных поздних исходах; неизвестные не исключены из учёта покрытия.</p>
{table(['Пара','Обучение','Удалено у границы','Поздние известные/все','TP/SL обучения','Текущий Net, ниж.','Net обучения на поздних'],validation)}
<p>Всего индивидуально проверены 13 пар, поздняя часть 162 входа, известны 156, неизвестны 6. Это историческое хронологическое разделение, а не новые проспективные данные: текущая контрольная конфигурация ранее подбиралась на 65 сделках позднего периода.</p>
<p>После обнаружения границ полного поиска область расширена до 0,01…24 с локальными множителями 0,8/0,9/1/1,1/1,2 (итоговый диапазон 0,008…28,8). Полный первоначальный максимум был +2 475,96 USDT, расширенный +3 684,15. Расширение увидело полную выборку, поэтому его поздняя проверка <strong>только исследовательская</strong>: {fmt(d['same_resolved_holdout_train_fit']['lower']['net'])} USDT на тех же 156 известных исходах. Её нельзя выдавать за независимое подтверждение. Таблица chronology CSV содержит расширенный вариант; первичный — primary_validation.json.</p>
<h2>Устойчивость и денежный риск</h2><p>Показаны шесть соседей ±10% без нового подбора, удаление одной лучшей сделки и максимальный запланированный SL-убыток после округления и комиссий. Это диагностика, не дополнительный фильтр отбора. Малые выборки особенно ненадёжны. На границах сетки точный глобальный максимум не установлен; близкие коэффициенты могут давать одинаковые округлённые цены.</p>
{table(['Пара','Соседи: min Net','Соседи: max Net','Без лучшей сделки','Макс. SL Net-убыток','Оценка выборки','Граница'],stability)}
<div class="warn">Широкие SL у ARB, NEAR, PEPE, SOL и SUI допускают расчётный убыток больше ставки 30 USDT. В текущем виртуальном менеджере нет закрытия по ликвидации: оно не добавлялось в исследование. Эти коэффициенты нельзя автоматически переносить в реальную маржинальную торговлю. SL 0,008 ATR у ADA и DOT близок к дискретности тика и издержкам; малое число сделок не подтверждает устойчивость.</div>
<h2>Что означает общий результат</h2><p>Входы зафиксированы по требованию: новый набор сигналов не генерировался, дополнительных фильтров нет. При новых выходах эти входы дают максимум 36 одновременно открытых позиций и 17 на одной паре. Это противоречит реальным лимитам 15 OPEN и одной OPEN на пару. Поэтому +3 684,15 — условная сумма по фиксированным историческим входам, <strong>не финансовый backtest исполнимого портфеля</strong>. Применение ограничений изменило бы набор сделок. Восстановленного полного потока Scanner/WallTracker для достоверного такого replay нет.</p>
<p>Исторический максимум найден; проверка переноса на поздние сделки отрицательная. Полученные коэффициенты сохранены для отдельного решения пользователя, автоматическое применение выключено. Следующая проверка требует новых данных и отдельно утверждённого протокола, без подбора на их результатах.</p>
<h2>Файлы и воспроизводимость</h2><ul>
<li><a href="pair_configuration.csv">Все 15 пар: CSV</a> · <a href="pair_configuration.json">JSON</a> · <a href="candidate_parameters.json">Кандидаты, research_only</a></li>
<li><a href="trade_outcomes.csv">Результаты каждой сделки и источники ATR</a> · <a href="inputs.json">Фиксированные входы и ATR</a> · <a href="excluded_trades.csv">Исключённые: 0</a> · <a href="unknown_outcomes.csv">Неизвестные контрольные исходы с ID</a></li>
<li><a href="primary_validation.json">Первичная хронологическая проверка</a> · <a href="chronological_validation.csv">Расширенная исследовательская проверка</a> · <a href="diagnostics.json">Совпадающие подвыборки и риски</a></li>
<li><a href="protocol.json">Протокол и SHA списка</a> · <a href="results.json">Полные метрики и соседние параметры</a> · <a href="search_records.csv">Весь поиск</a></li>
<li><a href="minute_manifest.json">Минутные данные</a> · <a href="tape_manifest.json">Архивы Bybit и SHA</a> · <a href="raw_validation.json">Независимая сверка 30 случаев / 15 пар</a> · <a href="replay_tests.txt">17 автоматических тестов</a></li></ul>
<p>Все 17 тестов пройдены, независимая сверка сырых архивов: 30/30. Рабочие модули, конфигурация, PostgreSQL и VPS не изменялись. Архивы сохранены на диске в research/market_archive_cache/ и исключены из Git.</p><small>Сгенерировано локально из замороженных результатов. Денежные результаты округлены только для отображения.</small></html>'''
    (OUT/'report.html').write_text(doc,encoding='utf-8')
    hashes={str(f.relative_to(OUT)):hashlib.sha256(f.read_bytes()).hexdigest() for f in OUT.iterdir() if f.is_file() and f.name!='artifact_hashes.json'}
    (OUT/'artifact_hashes.json').write_text(json.dumps(hashes,indent=2),encoding='utf-8')
    print(summary)
if __name__=='__main__':main()

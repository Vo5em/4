"""Russian report and plots for the frozen30-minute research only."""
import json,csv,gzip,html,hashlib,re
from pathlib import Path
import matplotlib
matplotlib.use('Agg')
import matplotlib.pyplot as plt
import numpy as np
OUT=Path(__file__).resolve().parent;OLD=OUT.parent/'atr_net_533_2026-12-12'
def read(name):return json.loads((OUT/name).read_text(encoding='utf-8-sig'))
def csvread(name):return list(csv.DictReader((OUT/name).open(encoding='utf-8-sig')))
def f(x):return '—' if x is None or x=='' else f'{float(x):,.2f}'.replace(',',' ')
def pct(x):return '—' if x is None or x=='' else f'{100*float(x):.1f}%'
def rg(m):return f(m['lower']['net']) if abs(m['lower']['net']-m['upper']['net'])<1e-8 else f(m['lower']['net'])+'…'+f(m['upper']['net'])
def cfg(m):return ' / '.join(f'{v:g}' for v in m['config'])
def table(headers,rows):return '<div class="scroll"><table><thead><tr>'+''.join('<th>'+html.escape(str(x))+'</th>' for x in headers)+'</tr></thead><tbody>'+''.join('<tr>'+''.join('<td>'+html.escape(str(x))+'</td>' for x in row)+'</tr>' for row in rows)+'</tbody></table></div>'
NAMES={'current':'Текущие коэффициенты /30 мин','old48_coefficients':'Оптимум48ч /30 мин','optimized':'Максимум нижней границы','risk30':'SL-убыток ≤30 USDT','robust':'Подбор без трёх лучших выигрышей','complete_only':'Без неизвестных; допускает OHLC-диапазон','point_only':'Только однозначные исходы всех533'}
def main():
    data=read('results.json');s=data['summary'];d=read('diagnostics.json');p=sorted(data['pairs'],key=lambda x:x['models']['optimized']['metrics']['lower']['net'],reverse=True)
    test_count=re.search(r'Ran (\d+) tests',(OUT/'replay_tests.txt').read_text()).group(1)
    stability=csvread('stability.csv');late=csvread('chronological_validation.csv');risk=csvread('risk.csv');trades=csvread('trade_outcomes.csv');raw=read('raw_validation.json')
    chart_pairs=[]
    fig,ax=plt.subplots(figsize=(12,7));y=np.arange(15)
    for offset,model,label in [(-.19,'current','Current TP/SL /30min'),(.19,'optimized','Best lower envelope /30min')]:
        lo=np.array([r['models'][model]['metrics']['lower']['net'] for r in p]);hi=np.array([r['models'][model]['metrics']['upper']['net'] for r in p])
        ax.barh(y+offset,lo,.38,label=label)
        ax.errorbar(lo,y+offset,xerr=np.vstack([np.zeros(15),hi-lo]),fmt='none',ecolor='#243747',capsize=3)
    ax.set_yticks(y,[r['symbol'].replace('USDT','') for r in p]);ax.invert_yaxis();ax.axvline(0,color='gray',lw=.8);ax.set_xlabel('Net USDT / all fixed Entries / fees7.2bps; whiskers=uncertainty');ax.legend();fig.tight_layout()
    fig.savefig(OUT/'pair_net.png',dpi=150);fig.savefig(OUT/'pair_net.svg');plt.close(fig)
    fig,ax=plt.subplots(figsize=(12,4))
    for model,label in [('current','Current'),('optimized','Maximum lower envelope'),('robust','Robust objective')]:
        rr=sorted([r for r in trades if r['model']==model],key=lambda r:(r['opened_at'].replace(' ','T'),int(r['id'])))
        low=np.cumsum([float(r['net_bound_lower']) for r in rr]);hi=np.cumsum([float(r['net_bound_upper']) for r in rr]);line=ax.plot(np.arange(1,534),low,label=label)[0]
        ax.fill_between(np.arange(1,534),low,hi,alpha=.12,color=line.get_color())
    ax.set(xlabel='Entry-ordered trade sequence',ylabel='Cumulative Net envelope, USDT (not equity)');ax.legend();fig.tight_layout();fig.savefig(OUT/'cumulative.png',dpi=150);fig.savefig(OUT/'cumulative.svg');plt.close(fig)
    summaries=[]
    for model in NAMES:
        m=s[model];l=m['lower'];dd=d['models'][model]
        summaries.append([NAMES[model],m['n'],rg(m),m['unknown_n'],m['ambiguous_n'],f"{l['TP']}/{l['SL']}/{l['TIME30']}",f"{dd['definite_TIME30_n']}…{dd['possible_TIME30_n']}",pct(l['WR']),f(l['PF']),f(l['drawdown_entry_order'])])
    mainrows=[];details=[];variants=[];stable=[];validation=[];costs=[];riskrows=[]
    for pair in p:
        m=pair['models'];b=m['optimized'];mm=b['metrics'];l=mm['lower'];fw=m['forward']['late_metrics']
        mainrows.append([pair['symbol'],pair['n'],cfg(m['current']),cfg(m['old48_coefficients']),cfg(b),rg(m['current']['metrics']),rg(m['old48_coefficients']['metrics']),rg(mm),pct(l['WR']),f(l['PF']),f(l['drawdown_entry_order']),rg(fw) if pair['forward_individual_fit'] else 'Мало данных',mm['unknown_n']])
        details.append([pair['symbol'],f"{l['wins']}/{l['losses']}",f(l['mean_net']),f(l['mean_win']),f(l['mean_loss']),f(l['mean_duration_seconds']/60),f(l['median_duration_seconds']/60),f"{l['TP']}/{l['SL']}/{l['TIME30']}",f"{pct(l['TP']/pair['n'])} / {pct(l['SL']/pair['n'])} / {pct(l['TIME30']/pair['n'])}"])
        variants.append([pair['symbol'],cfg(m['robust']),rg(m['robust']['metrics']),cfg(m['risk30']),rg(m['risk30']['metrics']),f(m['risk30']['max_SL_net_loss']),cfg(m['point_only']),rg(m['point_only']['metrics'])])
        st=next(r for r in stability if r['symbol']==pair['symbol'] and r['model']=='optimized')
        flags=[]
        if st['positive_only_with_best_trade']=='True':flags.append('Без лучшей сделки ≤0')
        if st['positive_only_with_top3']=='True':flags.append('Без топ-3 ≤0')
        if pair['small_sample']:flags.append('Малая выборка')
        if b['boundary']:flags.append('Граница поиска')
        stable.append([pair['symbol'],f(st['without_best_trade_net']),f(st['without_top3_positive_net']),pct(st['top3_share_positive']),f"{st['profitable_days_UTC_Entry']}/{st['losing_days_UTC_Entry']}",st['max_losing_streak'],f(st['neighbor_10pct_min_net'])+'…'+f(st['neighbor_10pct_max_net']),'; '.join(flags)])
        la=next(r for r in late if r['symbol']==pair['symbol'])
        validation.append([pair['symbol'],pair['train_n'],len(pair['purged_ids']),pair['late_n'],cfg(m['forward']) if pair['forward_individual_fit'] else 'Не подбирались',rg(fw) if pair['forward_individual_fit'] else '—',fw['unknown_n'],rg(m['current']['late_metrics']),la['matched_known_n'],f(la['matched_known_forward_lower']) if pair['forward_individual_fit'] else '—'])
        riskrows.append([pair['symbol'],f(m['current']['max_SL_net_loss']),f(m['old48_coefficients']['max_SL_net_loss']),f(b['max_SL_net_loss']),f(m['robust']['max_SL_net_loss']),f(m['risk30']['max_SL_net_loss'])])
    for model in ['current','old48_coefficients','optimized','robust','risk30','point_only']:
        m=s[model]
        costs.append([NAMES[model]]+[f(m['lower']['force_exit_cost_sensitivity'][str(bp)])+'…'+f(m['upper']['force_exit_cost_sensitivity'][str(bp)]) for bp in [0,1,2,5]])
    overlap=[]
    for model in NAMES:
        x=d['models'][model];g=x['gating_controls']['latest_us'];early=x['gating_controls']['earliest_us']
        overlap.append([NAMES[model],x['max_simultaneous_upper_case'],x['max_same_pair_upper_case'],g['accepted_n'],g['skipped_n'],rg(g['metrics']),early['accepted_n'],rg(early['metrics'])])
    quotes=d['all_timeout_quotes'];best=s['optimized'];rb=s['robust'];point=s['point_only'];bl=best['lower'];bounds=d['models']['optimized'];g=bounds['gating_controls']['latest_us'];hold=s['forward_late'];matched=d['late_same_known']
    fragile=[r['symbol'] for r in stability if r['model']=='optimized' and r['positive_only_with_top3']=='True']
    summary=f'''533 сделки / 15 пар / удержание до30мин / Maker3.6+3.6bps.
Лучший исследованный кандидат по нижней границе Net: {rg(best)} USDT, неизвестных {best['unknown_n']}.
Полностью однозначный контроль на всех533: {rg(point)} USDT.
Текущие коэффициенты при30мин: {rg(s['current'])} USDT.
Старый48ч оптимум при30мин: {rg(s['old48_coefficients'])} USDT.
Устойчивый к топ-3 выигрышам подбор: {rg(rb)} USDT, неизвестных {rb['unknown_n']}.
Лимит SL-убытка30: {rg(s['risk30'])} USDT, совпал с основным кандидатом.
Поздняя часть: {rg(hold)} USDT /{hold['n']} сделок, неизвестных {hold['unknown_n']}.
Гарантированные/возможные TIME30: {bounds['definite_TIME30_n']}/{bounds['possible_TIME30_n']}.
Это фиксированные исторические Entry, не полный backtest портфеля. Production не изменялся.
'''
    (OUT/'summary_ru.txt').write_text(summary,encoding='utf-8')
    doc=f'''<!doctype html><html lang="ru"><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1"><title>ATR TP/SL — 533 сделки /30 минут</title>
<style>body{{font:16px/1.6 system-ui,sans-serif;color:#142738;background:#f4f7fa;margin:auto;max-width:1550px;padding:32px}}h1,h2{{line-height:1.2}}h2{{margin-top:42px}}.card{{background:white;padding:24px;border-radius:12px;margin:20px 0}}.warn{{background:#fff0db;border-left:5px solid #bf6500;padding:20px}}table{{border-collapse:collapse;width:100%;font-size:14px;background:white}}th,td{{padding:10px;border-bottom:1px solid #dfe6ed;text-align:right;white-space:nowrap}}th:first-child,td:first-child{{text-align:left}}th{{background:#dfeaf2}}.scroll{{overflow-x:auto}}img{{width:100%;max-width:1300px}}code{{background:#e5edf3;padding:3px}}a{{color:#075b9c}}small{{color:#526779}}</style>
<h1>ATR TP/SL на 533 сделках: удержание до 30 минут</h1><p>12 декабря 2026 · исследование · 15 пар · Maker/Maker 7,2 bps · прежний срез рыночных данных до 14:08 UTC /17:08 МСК</p>
<div class="card"><strong>Лучший исследованный кандидат по нижней границе: {rg(best)} USDT.</strong><p>Это диапазон возможного Net выбранной конфигурации, а не точная прибыль: {best['unknown_n']} исходов неизвестны. Для всех 533 однозначно установленных исходов найден отдельный контрольный вариант: <strong>+{rg(point)} USDT</strong>. Сделки не исключались ни в одном варианте.</p></div>
<div class="warn"><strong>Поздняя проверка не подтверждает устойчивую положительную прибыль.</strong> Подбор только на ранней части дал {rg(hold)} USDT на {hold['n']} поздних сделках, из них {hold['unknown_n']} исходов неизвестны. Текущие коэффициенты на тех же входах: {rg(s['current_same_late'])} USDT. Исторический максимум и устойчивость — разные результаты; этот период ранее уже анализировался.</div>
<h2>Общий результат по фиксированным входам</h2><p>Все суммы — USDT после обеих комиссий. «Неизв.» — нехватка предельной временной детализации; «Неоднозн.» включает также известный OHLC-интервал с неустановленным порядком барьеров. Нижняя и верхняя границы — допустимые крайние исходы, не доверительные интервалы и не прогноз. W/R, PF, DD и числа TP/SL/TIME в таблицах относятся к сценарию нижней границы, если не указано иначе.</p>
{table(['Вариант','N','Net, границы','Неизв.','Неоднозн.','TP/SL/TIME, ниж.','TIME точно…возможно','Win Rate, ниж.','PF, ниж.','DD по Entry, ниж.'],summaries)}
<p>Для основного кандидата {bounds['definite_TIME30_n']} закрытия точно происходят по времени, ещё до {bounds['possible_TIME30_n']-bounds['definite_TIME30_n']} допускаются неопределённостью. Нижний сценарий: TP {bl['TP']} ({pct(bl['TP']/533)}), SL {bl['SL']} ({pct(bl['SL']/533)}), TIME30 {bl['TIME30']} ({pct(bl['TIME30']/533)}). Неопределённые исходы нельзя трактовать как фактически подтверждённые проигрыши или выигрыши.</p>
<h2>Главная таблица: все 15 пар</h2><p>Сортировка по нижней границе максимального исследованного Net. TP/SL — независимые множители ATR. Последний Net — отдельный подбор на обучении и его применение к поздней части, а не применение коэффициентов полного исторического максимума. Таблица прокручивается по горизонтали.</p>
{table(['Пара','N','Текущие TP/SL','Оптимум48ч TP/SL','Новые TP/SL','Текущие Net30','Опт.48ч Net30','Новые Net30','WR, ниж.','PF, ниж.','DD, ниж.','Train→late Net30','Неизв., новые'],mainrows)}
<img src="pair_net.png" alt="Текущие и новые параметры по каждой паре, с диапазонами Net">
<h2>Длительность и типы закрытия</h2><p>Указаны минуты фактического модельного исполнения. Решение о принудительном закрытии принимается ровно через 1 800 секунд; исполнение допускает только явно зарегистрированную задержку до первой доступной цены. Для минутных событий внутри свечи время — интервал; в средних и медианах ниже используется его верхняя граница. Это не точная секундная оценка таких выходов.</p>
{table(['Пара','Победы/поражения, ниж.','Средний Net','Средний выигрыш','Средний проигрыш','Среднее, мин','Медиана, мин','TP/SL/TIME','Доли TP/SL/TIME'],details)}
<h2>Устойчивый, риск-ограниченный и однозначный варианты</h2><p>«Устойчивый» — отдельно заданная цель: максимизировать Net после вычитания трёх крупнейших положительных результатов <em>каждой пары</em> (или всех положительных, если их меньше трёх). В полном Net и числе сделок эти сделки сохранены. Это проверка чувствительности к выигрышам, а не доказанная универсальная конфигурация. Её полный результат: {rg(rb)} USDT.</p>
<p>Вариант риска допускает только клетки, где максимальный расчётный SL-убыток любой сделки пары, включая tick rounding и две базовые комиссии, ≤30 USDT. Он совпал с основным найденным кандидатом. «Однозначный» требует отсутствия и неизвестных исходов, и неопределённости очередности на всех 533 входах; это контроль полноты данных, а не фильтр отдельных сделок.</p>
{table(['Пара','Устойчивые TP/SL','Устойчивый Net','SL≤30 TP/SL','SL≤30 Net','Макс. SL-убыток','Однозначные TP/SL','Однозначный Net'],variants)}
<h2>Диагностика зависимости от выигрышей</h2><p>Дни сгруппированы по дате Entry в UTC. Доля топ-3 — доля в сумме положительных результатов, не в итоговом Net. Серия убытков и DD считаются в порядке Entry. Проверены шесть соседей: TP ±10%, SL ±10% по отдельности и оба одновременно в одинаковом направлении; повторного подбора нет.</p>
{table(['Пара','Net без лучшей','Net без топ-3 выигрышей','Топ-3 / положит. прибыль','Дни плюс/минус','Макс. серия убытков','Net соседей ±10%','Ограничения'],stable)}
<p>Положительный нижний результат исчезает после удаления трёх лучших выигрышей у: {', '.join(fragile) if fragile else 'ни одной пары'}. Это диагностический признак зависимости от небольшого числа событий, не основание исключать сделки. Результаты всех трёх основных вариантов сохранены в stability.csv.</p>
<h2>SL и денежный риск</h2><p>Максимальный плановый SL-убыток, USDT, с tick rounding и двумя комиссиями:</p>
{table(['Пара','Текущие','Оптимум48ч','Новые30мин','Устойчивые','SL≤30'],riskrows)}
<div class="warn">Ограничение SL≤30 не воспроизводит ликвидацию Bybit и не гарантирует максимальный реальный убыток: разрывы цены, задержка исполнения и дополнительные издержки могут его увеличить. В действующем виртуальном движке нет моделирования ликвидации. Широкие SL прежнего 48-часового оптимума, превышающие маржу, показаны явно. Очень узкие SL, включая ADA, зависят от минимального тика и комиссий.</div>
<h2>Хронологическая проверка</h2><p>Ранние 70% каждой пары — кандидаты обучения, последние 30% — проверка. Обучающие входы, чей дедлайн или доступное исполнение на дедлайне достигает начала проверки, удалены из обучения. Коэффициенты и локальное уточнение выбирались только по ранней части. Минимум — 3 обучающих и 3 поздних сделки; DOGE и LTC не получают индивидуального проверочного подбора, поскольку поздних сделок только по две.</p>
{table(['Пара','Обучение','Удалено у границы','Поздние N','TP/SL обучения','Поздний Net','Неизв.','Текущие на поздних','Оба известны N','Подбор на обоих известных, ниж.'],validation)}
<p>Индивидуально проверены 13 пар, всего {hold['n']} поздних входа. На одинаковой подвыборке, где исходы известны у обеих моделей ({matched['n']} входов): подбор {rg(matched['forward'])}, текущие {rg(matched['current'])} USDT. Это контроль совпадающего покрытия, не отбор по прибыли. Все остальные остаются в основной проверке с диапазонами.</p>
<p><strong>Проверка не полностью независима:</strong> тот же поздний период уже использовался в прежних исследованиях и выборе текущих коэффициентов. Область поиска унаследована из расширенного исследования 533 сделок. В рамках этого запуска поздние результаты не использовались для выбора обучающих коэффициентов; проспективного подтверждения на новых данных нет.</p>
<h2>Пересечения позиций и лимиты бота</h2><p>Для каждого фиксированного Entry рассчитано время возможного выхода. Максимальные пересечения ниже используют наиболее позднее допустимое время. Затем отдельно выполнены два синтетических последовательных контроля: принимать доступные исторические Entry при одной OPEN на пару и глобальном лимите15, освобождая слот по раннему или позднему допустимому времени выхода. При совпадении времени выход обрабатывается перед входом; одновременные Entry упорядочены по ID.</p>
{table(['Вариант','Макс. OPEN, позд.','Макс. на пару, позд.','Принято, позд.','Пропущено','Net принятых, позд.','Принято, ран.','Net принятых, ран.'],overlap)}
<p>Основной кандидат: не более {bounds['max_simultaneous_upper_case']} одновременно, до {bounds['max_same_pair_upper_case']} на одной паре. Лимит15 не является узким местом этой конфигурации; ограничение одной позиции на пару нарушается. С поздним освобождением слота принято {g['accepted_n']} из533, Net {rg(g['metrics'])} USDT.</p>
<p>Это дополнительные <strong>синтетические проверки расписания фиксированных входов</strong>, а не достоверно восстановленная торговля бота. Неопределённые интервалы выхода могут изменить набор принятых Entry; ранний/поздний варианты — отдельные допущения, не гарантированные границы портфельного Net. Полного потока Scanner/WallTracker и новых сценариев нет. Основной анализ всех533 не фильтровался по этим ограничениям.</p>
<h2>Данные и правило30 минут</h2><p>Исходный inputs.json побайтово совпадает с предыдущим исследованием: 515 архивных +18 новых CLOSED; отбор только по 0≤Entry−первый Point1&lt;600с. Моменты Entry, направления, пары и все533 сделки сохранены. Дополнительных фильтров стратегии или результата нет. Для85 использован сохранённый сценарный frozen ATR; для448 — прежняя реконструкция RMA ATR(14) на Entry по последним499 закрытым5m свечам с минимумом250 непрерывных свечей. ATR не пересчитывается во время развития сделки. Entry-реконструкция448 не является доказанным оригинальным ATR сценария; это прежнее явно оговорённое приближение.</p>
<p>TP/SL = Entry ± k×ATR_price с Decimal и наружным tick rounding действующего бота. При первом достижении до или ровно на дедлайне закрытие по барьеру; при неустановленном порядке сохраняется диапазон. После дедлайна TP/SL больше не проверяются. Если барьеры не достигнуты, TIME30 исполняется по первой доступной цене в момент дедлайна или после него, без поиска лучшего принта.</p>
<p>Все проверенные архивы Bybit использованы локально, повторного скачивания не было. Для извлечения цен на границе повторно прочитаны167 локальных архивов с проверкой SHA256; предыдущая gzip CRC-проверка сохранена. Барьерная хронология использует прежние рекорды экстремумов и закрытые1m свечи. Для {quotes['public_print']} дедлайнов найден первый публичный принт, для {quotes['minute_open']} — первое доступное открытие минутной свечи после дедлайна. Средняя задержка всех533 цен {f(quotes['mean_delay_seconds'])}с, максимальная {f(quotes['max_delay_seconds'])}с. Все533 цены оказались строго после точной микросекундной границы; задержки записаны по ID.</p>
<p>У минутной свечи, пересекающей дедлайн, используется только её открытие, если оно уже известно к дедлайну. Её будущие High/Low/Close не используются. Если перед дедлайном остался ненаблюдаемый интервал и более ранний выход не доказан, исход помечен UNKNOWN. Возможные TP/SL/TIME формируют границы, а не выдуманный результат. В trade_outcomes.csv поле net_point для UNKNOWN и неоднозначных случаев пустое; причины и интервалы сохранены отдельно. Пустое значение не заменяется нулём.</p>
<h2>Комиссии и вынужденный выход</h2><p>Номинал750 USDT, маржа30, плечо25x; повторного умножения на плечо нет. <code>gross=750×(Exit/Entry−1)×direction</code>; <code>fees=750×0.00036+750×Exit/Entry×0.00036</code>; <code>Net=gross−fees</code>. Базовая модель всегда Maker3,6+3,6bps, как в предыдущем исследовании.</p>
<p>TP/SL исполняются по идеальной округлённой цене барьера прежней методики. TIME30 — по первой доступной публичной цене, без обещания maker-исполнения. Ни эта цена, ни свечи не доказывают реальную maker-очередь. Отдельно добавлены условные 1/2/5bps только на номинал принудительного выхода; это чувствительность к дополнительной комиссии/проскальзыванию, не утверждение о тарифе Bybit. Для каждого уровня издержек крайние исходы заново сопоставлены, без повторного подбора коэффициентов.</p>
{table(['Вариант','Базовые7,2bps','+1bp на TIME-выход','+2bps на TIME-выход','+5bps на TIME-выход'],costs)}
<h2>Поиск и сравнение с48 часами</h2><p>Оси TP и SL независимы: 21 значение от0,01 до24 ATR плюс текущие и прежние48ч коэффициенты как контрольные точки полного поиска; локальное уточнение0,8/0,9/1/1,1/1,2 вокруг победителей каждой цели. Все исследованные клетки повторно сопоставлены между полными целями, поэтому ограниченный вариант не выигрывает у неограниченного только из-за разных локальных центров. Обучение использует только исходную сетку и собственное раннее уточнение. Это конечный широкий поиск, не доказательство глобального непрерывного оптимума; граничные решения отмечены.</p>
<p>Из-за неизвестных исходов точный максимальный исторический Net всех возможных конфигураций не установлен. Основной критерий — максимальная нижняя граница суммы по всем533; выбранный кандидат имеет диапазон {rg(best)}. Сумма лучших верхних границ среди всех исследованных клеток — {f(d['optimistic_grid_envelope']['net'])} USDT, она не является подтверждённой или обязательно достижимой прибылью. При требовании однозначного результата всех533 максимум среди допустимых исследованных клеток {rg(point)} USDT. Ни один UNKNOWN не был исключён ради роста Net.</p>
<p>Прежний максимум48ч составлял +3 684,15 USDT, текущие коэффициенты в прежнем replay давали −239,19…−233,29. При30мин прежние оптимальные коэффициенты дают {rg(s['old48_coefficients'])}, текущие — {rg(s['current'])}. Сравнение показывает изменение горизонта и числа вынужденных выходов; прежние реальные Exit/Net не использовались как новые результаты.</p>
<img src="cumulative.png" alt="Накопленные границы Net по фиксированной последовательности Entry">
<h2>Проверки и файлы</h2><p>Все{test_count} автоматических теста пройдены: комиссии, rounding, LONG/SHORT, точная граница1800с, запрет барьеров после неё, первый принт TIME30, неизвестные исходы, неполные свечи, риск-ограничение, максимум среди исследованных клеток, сохранение533 входов, purge и неизменность текущей конфигурации. Независимая сверка непосредственно сырых CSV: {raw['tested_cases']} уникальных пар «ID/модель», все15 пар, {raw['TIME30_cases']} TIME30, ошибок {len(raw['errors'])}.</p>
<ul><li><a href="pair_configuration.csv">Главная таблица CSV</a> · <a href="pair_configuration.json">JSON</a> · <a href="candidate_parameters.json">Все варианты коэффициентов (research_only)</a></li>
<li><a href="trade_outcomes.csv">Все сделки, длительности и интервалы</a> · <a href="unknown_outcomes.csv">Неизвестные исходы с причинами</a> · <a href="timeout_prices.json">Первые цены на границе и задержки</a></li>
<li><a href="stability.csv">Устойчивость</a> · <a href="risk.csv">Риск всех вариантов</a> · <a href="chronological_validation.csv">Поздняя проверка</a> · <a href="diagnostics.json">Пересечения и контроль расписания</a></li>
<li><a href="results.json">Полные результаты</a> · <a href="search_records.csv">Весь поиск и SL-риск каждой клетки</a> · <a href="protocol.json">Протокол</a> · <a href="inputs.json">Фиксированная выборка</a></li>
<li><a href="timeout_archive_receipts.json">SHA использованных архивов</a> · <a href="raw_validation.json">Независимая сверка</a> · <a href="replay_tests.txt">Тесты</a> · <a href="../atr_net_533_2026-12-12/report.html">Предыдущий48ч отчёт</a></li></ul>
<p><strong>Изменения только в research/atr_net_533_time30_2026-12-12/.</strong> Действующие коэффициенты, код бота, PostgreSQL, VPS и Telegram не изменялись. Deployment и restart не выполнялись. Кандидаты не применяются автоматически.</p></html>'''
    doc=re.sub(r'(?<=[А-Яа-яёЁ])(?=\d)|(?<=\d)(?=[А-Яа-яёЁ])',' ',doc)
    (OUT/'report.html').write_text(doc,encoding='utf-8')
    (OUT/'artifact_hashes.json').write_text(json.dumps({x.name:hashlib.sha256(x.read_bytes()).hexdigest() for x in OUT.iterdir() if x.is_file() and x.name!='artifact_hashes.json'},indent=2),encoding='utf-8')
    print(summary)
if __name__=='__main__':main()

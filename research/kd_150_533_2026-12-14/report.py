from adapter import *
import re
import pandas as pd
import matplotlib
matplotlib.use('Agg')
import matplotlib.pyplot as plt
def f(x):return '—' if x is None or x=='' else f'{float(x):,.2f}'.replace(',',' ')
def pct(x):return '—' if x is None else f'{100*float(x):.2f}%'
def coef(x):return '—' if x is None else f'{float(x):.8f}'.rstrip('0').rstrip('.')
def kdstr(x):return '∞' if x=='infinity' else f(x)
def table(headers,rows):
    import html
    return '<div class="scroll"><table><thead><tr>'+''.join('<th>'+html.escape(str(x))+'</th>' for x in headers)+'</tr></thead><tbody>'+''.join('<tr>'+''.join('<td>'+html.escape(str(x))+'</td>' for x in r)+'</tr>' for r in rows)+'</tbody></table></div>'
def shortdate(x):return datetime.fromisoformat(x).strftime('%d.%m %H:%M')
def charts():
    (OUT/'charts').mkdir(exist_ok=True);analysis=load('analysis.json');groups=load('period_boundaries.json');equity=pd.read_csv(OUT/'equity_sequence.csv');fig,axs=plt.subplots(2,1,figsize=(14,8))
    axs[0].plot(equity.Entry_index_all533,equity.A_cumulative,label='A old / all533 Entries');axs[0].plot(equity.Entry_index_all533,equity.B_known_cumulative,label='B qualified subtotal /508; gaps=NO_CONFIG')
    for x in equity[equity.B_status!='QUALIFIED'].Entry_index_all533:axs[0].axvline(x,color='gray',alpha=.13,lw=1)
    for cut in np.cumsum([g['n_original'] for g in groups])[:-1]:axs[0].axvline(cut+.5,color='black',ls='--',alpha=.4)
    axs[0].set(title='Frozen policies, original533 Entry index; B is NOT a complete533 policy',xlabel='Entry index',ylabel='Cumulative Net USDT (not account equity)');axs[0].legend(fontsize=9)
    matched=equity[equity.B_status=='QUALIFIED'];axs[1].plot(np.arange(1,len(matched)+1),matched.A_matched_cumulative,label='A on exact B subset');axs[1].plot(np.arange(1,len(matched)+1),matched.B_known_cumulative,label='B on same subset');axs[1].set(title=f'Fair comparison: same{len(matched)} historical Entries',xlabel='Matched Entry index',ylabel='Cumulative Net USDT');axs[1].legend();fig.tight_layout();fig.savefig(OUT/'charts/cumulative.png',dpi=150);fig.savefig(OUT/'charts/cumulative.svg');plt.close(fig)
    fig,ax=plt.subplots(figsize=(12,4));x=np.arange(4);models=['A_all533','A_matched_to_B','B_qualified'];labels=['Old A /533','Old A on B subset','New B subset']
    for shift,model,label in zip([-.25,0,.25],models,labels):ax.bar(x+shift,[q['metrics']['lower']['net'] for q in analysis['periods'][model]],.25,label=label)
    ax.set_xticks(x,['Q'+str(i) for i in range(1,5)]);ax.set(title='One frozen configuration; PnL allocated by Entry quarter',ylabel='Net USDT');ax.legend();ax.axhline(0,color='gray',lw=.8);fig.tight_layout();fig.savefig(OUT/'charts/quarter_comparison.png',dpi=150);fig.savefig(OUT/'charts/quarter_comparison.svg');plt.close(fig)
    periods=pd.read_csv(OUT/'pair_periods.csv');syms=sorted(periods.symbol.unique());fig,axs=plt.subplots(1,2,figsize=(16,8));matrix=[]
    for ax,model,title in zip(axs,['A_all533','B_full_coverage'],['A old: per-pair Entry-quarter Net','B: NO_CONFIG is not zero PnL']):
        values=np.full((15,4),np.nan);text={}
        for i,sym in enumerate(syms):
            for j in range(4):
                row=periods[(periods.symbol==sym)&(periods.model==model)&(periods.period==j+1)].iloc[0]
                if row.status=='N=0':text[i,j]='N=0'
                elif row.status=='NO_CONFIG':text[i,j]='NO_CFG\nN='+str(int(row.n))
                else:values[i,j]=row.Net_known_lower;text[i,j]=f'{row.Net_known_lower:.1f}\nN={int(row.n)}'
        cmap=plt.get_cmap('RdBu').copy();cmap.set_bad('#e0e5e9');lim=max(1,float(np.nanmax(abs(values))));im=ax.imshow(values,cmap=cmap,vmin=-lim,vmax=lim,aspect='auto');ax.set_yticks(range(15),[s.replace('USDT','') for s in syms]);ax.set_xticks(range(4),['Q1','Q2','Q3','Q4']);ax.set_title(title)
        for (i,j),txt in text.items():ax.text(j,i,txt,ha='center',va='center',fontsize=8)
        fig.colorbar(im,ax=ax,label='USDT')
    fig.tight_layout();fig.savefig(OUT/'charts/pair_quarters.png',dpi=150);fig.savefig(OUT/'charts/pair_quarters.svg');plt.close(fig)
    daily=pd.read_csv(OUT/'daily_realized_Net.csv');weekly=pd.read_csv(OUT/'weekly_realized_Net.csv');fig,axs=plt.subplots(1,2,figsize=(15,4.5));b=daily[daily.model=='B_qualified'].sort_values('Exit_day_UTC');axs[0].bar(np.arange(len(b)),b.Net_lower);axs[0].set_xticks(np.arange(len(b)),b.Exit_day_UTC.str[5:],rotation=60);axs[0].set(title='B: modeled realized Net by exit day (UTC)',ylabel='USDT');w=weekly[weekly.model=='B_qualified'].sort_values('ISO_week');axs[1].bar(np.arange(len(w)),w.Net_lower);axs[1].set_xticks(np.arange(len(w)),w.ISO_week);axs[1].set(title='B: modeled realized Net by ISO week (UTC)',ylabel='USDT');fig.tight_layout();fig.savefig(OUT/'charts/calendar_profit.png',dpi=150);fig.savefig(OUT/'charts/calendar_profit.svg');plt.close(fig)
def main():
    charts();a=load('analysis.json');selected=load('selection_results.json');pairs=load('pair_configuration.json');groups=load('period_boundaries.json');periods=pd.read_csv(OUT/'period_comparison.csv');pp=pd.read_csv(OUT/'pair_periods.csv');raw=load('raw_validation.json');test_count=re.search(r'Ran (\d+) tests',(OUT/'tests.log').read_text()).group(1)
    A=a['totals']['A_all533'];AM=a['totals']['A_matched_to_B'];B=a['totals']['B_qualified'];d=a['distribution']['B_qualified'];n=a['n_qualified'];missing=a['no_config_pairs']
    main_rows=[];pair_compare=[];stress=[];duration=[];neighbor_rows=[];pair_quarters=[]
    for p in pairs:
        s=next(x for x in selected['pairs'] if x['symbol']==p['symbol'])['selection'];m=s['metrics']['lower'] if s else None
        main_rows.append([p['symbol'],p['n_original'],coef(p['B_k_tp']),coef(p['B_k_sl']),f"{p['B_wins']}/{p['B_losses']}" if s else '—',kdstr(p['B_KD']),pct(p['B_WR']),f(p['B_Net']),f(p['B_without_top3']),f(p['B_max_SL_loss']),f(p['B_max_TP_bps']),'ДА'+('; мало N' if p['small_sample'] else '') if s else 'Допустимая конфигурация не найдена'])
        pair_compare.append([p['symbol'],p['n_original'],kdstr(p['A_KD']),kdstr(p['B_KD']),pct(p['A_WR']),pct(p['B_WR']),f(p['A_Net']),f(p['B_Net']),f(p['A_mean_Net']),f(p['B_Net']/p['n_original']) if s else '—',f(p['A_DD_Entry']),f(p['B_DD_Entry'])])
        cells=[]
        for i in range(1,5):
            q=pp[(pp.symbol==p['symbol'])&(pp.model=='B_full_coverage')&(pp.period==i)].iloc[0]
            cells.append('N=0' if q.status=='N=0' else 'NO_CONFIG; N='+str(int(q.n)) if q.status=='NO_CONFIG' else f"N={int(q.n)}; Net={f(q.Net_known_lower)}")
        pair_quarters.append([p['symbol'],*cells])
        if s:
            rr=[r for r in load('inputs.json') if r['symbol']==p['symbol']];values={int(i):v for i,v in json.loads(gzip.decompress((OUT/'B_frozen_outcomes.json.gz').read_bytes())).items()};derived=stats(rr,values);l=derived['lower']
            stress.append([p['symbol'],f(l['net']),f(l['cost_stress']['1']['Net']),kdstr(l['cost_stress']['1']['KD']),f(l['cost_stress']['2']['Net']),kdstr(l['cost_stress']['2']['KD'])])
            duration.append([p['symbol'],p['n_original'],derived['closed_15']['lower'],derived['closed_30']['lower'],derived['closed_45']['lower'],l['after45_count'],f(l['median_duration_seconds']/60),f(l['max_duration_seconds']/3600)])
            valid=[x for x in s['neighbors'] if x['metrics']['unknown']==0];nets=[x['metrics']['lower']['net'] for x in valid];neighbor_rows.append([p['symbol'],f(m['without_best_trade_net']),f(m['without_top3_positive_net']),pct(m['top3_share_positive']),f(min(nets))+'…'+f(max(nets)) if nets else '—',sum(x['all_constraints_pass'] for x in s['neighbors'])])
    compare=[]
    for model,label in [('A_all533','A: старый, все533'),('A_matched_to_B','A: те же входы, что B'),('B_qualified','B: только допустимые пары')]:
        m=a['totals'][model];l=m['lower'];compare.append([label,m['n'],f(l['net']),kdstr(l['KD']),pct(l['WR']),f(l['mean_net']),f(l['drawdown_entry_order']),pct(m['closed_30']['lower']/m['n']),pct(m['closed_45']['lower']/m['n'])])
    quarter=[];quarter_details=[];realized=[]
    for g in groups:
        qA=next(x['metrics'] for x in a['periods']['A_all533'] if x['period']==g['period']);qAM=next(x['metrics'] for x in a['periods']['A_matched_to_B'] if x['period']==g['period']);qB=next(x['metrics'] for x in a['periods']['B_qualified'] if x['period']==g['period']);l=qB['lower']
        quarter.append([g['period'],shortdate(g['start_UTC'])+' → '+shortdate(g['end_exclusive_UTC']),g['n_original'],qB['n'],g['n_original']-qB['n'],f(qA['lower']['net']),f(qAM['lower']['net']),f(l['net']),kdstr(l['KD']),pct(l['WR'])])
        quarter_details.append([g['period'],qB['n'],f"{l['TP']}/{l['SL']}",kdstr(l['KD']),pct(l['WR']),f(l['net']),f(l['mean_net']),f(l['drawdown_entry_order']),pct(qB['closed_15']['lower']/qB['n']),pct(qB['closed_30']['lower']/qB['n']),pct(qB['closed_45']['lower']/qB['n']),l['after45_count']])
        realized.append([g['period'],a['totals']['A_matched_to_B']['realized_exit_periods'][str(g['period'])]['n_closed'],f(a['totals']['A_matched_to_B']['realized_exit_periods'][str(g['period'])]['Net_lower']),a['totals']['B_qualified']['realized_exit_periods'][str(g['period'])]['n_closed'],f(a['totals']['B_qualified']['realized_exit_periods'][str(g['period'])]['Net_lower'])])
    distribution=[]
    for model,label in [('A_all533','A все533'),('A_matched_to_B','A совпадающий набор'),('B_qualified','B допустимые пары')]:
        x=a['distribution'][model];distribution.append([label,x['n'],x['profitable_periods'],x['losing_periods'],x['best_period'],pct(x['best_period_share_total_Net']),x['worst_period'],f(x['worst_period_Net']),f(x['Net_without_best_period']),f(x['Net_without_top3_trades'])])
    gate=[]
    for model,v in a['portfolio_controls'].items():gate.append([model,v['original_n'],v['max_simultaneous_fixed_Entries'],v['max_simultaneous_same_pair'],v['accepted_n'],f(v['metrics']['lower']['net']),kdstr(v['metrics']['lower']['KD'])])
    # Show rejection frontiers without converting them into B or a fallback.
    scans=json.loads(gzip.decompress((OUT/'search_records.json.gz').read_bytes()));frontiers=[]
    for symbol in missing:
        rr=[x for x in scans if x['symbol']==symbol and x['admissible_geometry']];bestnet=max(rr,key=lambda x:x['Net_lower']);bestkd=max(rr,key=lambda x:((float('inf') if x['losses']==0 else x['wins']/x['losses']),x['Net_lower']))
        frontiers.append({'symbol':symbol,'n':bestnet['n'],'searched_cells':next(p['searched_cells'] for p in selected['pairs'] if p['symbol']==symbol),'max_Net_diagnostic':bestnet,'max_KD_diagnostic':bestkd})
    save('rejected_frontiers.json',frontiers)
    reject_rows=[[x['symbol'],x['n'],x['searched_cells'],f(x['max_Net_diagnostic']['Net_lower']),kdstr(x['max_Net_diagnostic']['KD']),pct(x['max_Net_diagnostic']['WR']),kdstr(x['max_KD_diagnostic']['KD']),f(x['max_KD_diagnostic']['Net_lower'])] for x in frontiers]
    fragile=[p['symbol'] for p in pairs if p['B_without_top3'] is not None and p['B_without_top3']<=0]
    summary=f'''Все533 Entry исследованы. Допустимый K/D>1 и Net>0 найден для13/15 пар,508 Entry.
ADA/DOT: допустимая конфигурация не найдена,25 Entry. Полного допустимого B на533 нет.
A старый533: {A['lower']['net']:.2f}USDT. A на том же508: {AM['lower']['net']:.2f}. B508: {B['lower']['net']:.2f}.
B K/D={B['lower']['KD']:.4f}, WR={100*B['lower']['WR']:.2f}%; каждое ограничение проверено отдельно для каждой пары.
Общие временные четверти Entry:133/133/133/134; у B настроено118/126/131/133.
B Net Q1..Q4:337.66 /310.21 /197.79 /-9.23.
3 прибыльные четверти,1 убыточная; лучшая40.37% итогового Net. Без лучшей четверти498.77; без3 лучших сделок804.29.
Коэффициенты выбраны на всей истории и заморожены; четверти НЕ являются независимым OOS.
Рабочий бот, TP/SL, TIME30, БД и VPS не изменялись.
'''
    (OUT/'summary_ru.txt').write_text(summary,encoding='utf-8')
    doc=f'''<!doctype html><html lang="ru"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>False Breakout: K/D&gt;1 по каждой паре</title><style>body{{font:16px/1.6 system-ui,sans-serif;color:#142738;background:#f4f7fa;margin:auto;max-width:1550px;padding:32px}}h1,h2{{line-height:1.2}}h2{{margin-top:42px}}.card{{background:white;padding:22px;border-radius:12px;margin:20px 0}}.warn{{background:#fff0db;border-left:5px solid #bf6500;padding:20px}}table{{border-collapse:collapse;width:100%;font-size:14px;background:white}}th,td{{padding:10px;border-bottom:1px solid #dfe6ed;text-align:right;white-space:nowrap}}th:first-child,td:first-child{{text-align:left}}th{{background:#dfeaf2}}.scroll{{overflow-x:auto}}img{{width:100%;max-width:1450px}}a{{color:#075b9c}}details{{margin:20px 0}}summary{{cursor:pointer;font-weight:bold}}</style>
<h1>TP≤150bps: больше побед, чем поражений, по каждой паре</h1><p>14 декабря2026 ·533 исторических Entry · подбор на всей выборке · коэффициенты заморожены перед четырьмя периодами</p>
<p><strong>Для всех15 пар одновременно допустимый набор не найден.</strong>13 пар проходят все условия на508 Entry. ADA/DOT с25 Entry остаются без допустимой конфигурации в исследованной сетке. Ниже они показаны явно, без нулевого PnL или подмены параметров.</p>
<h2>1. Индивидуальные TP/SL всех15 пар</h2><p>K/D считается по положительному/отрицательному Net после базовых комиссий. Каждый выбранный ряд отдельно имеет wins&gt;losses, WR&gt;50%, Net&gt;0, TP≤150bps после tick rounding, TP Net&gt;0 на каждом Entry и плановый SL-убыток≤30USDT. Последний столбец не использует средний K/D портфеля.</p>
{table(['Пара','N исходных','kTP','kSL','Победы/поражения','K/D','WR','Net USDT','Без3 лучших','Макс.SL-убыток','Max TP,bps','Все условия'],main_rows)}
<p>∞ означает отсутствие наблюдённых убытков, не доказанное отсутствие риска: LTC6/0 и NEAR12/0 имеют малые выборки. Дополнительная устойчивость к топ-3 не была скрытым обязательным условием: {', '.join(fragile)} проходят новый запрос, но их Net становится неположительным без трёх лучших выигрышей.</p>
<h2>2. Сравнение исторической прибыли</h2>
{table(['Набор','N','Net','Общий K/D','WR','Средний Net','DD Entry','Закрыто≤30','Закрыто≤45'],compare)}
<div class="warn"><strong>836,43USDT — результат B на508, не полный результат533.</strong> На идентичном наборе старый A даёт877,99, то есть B ниже на41,56USDT. Старые865,94 относятся ко всем533, включая25 Entry ADA/DOT. Полного допустимого B для533 нет: его финансовый итог не определён, а не равен836,43 или нулю для недостающих сигналов. Охват всех533 сохранён в CSV с NO_ADMISSIBLE_CONFIG.</div>
<h2>3. Прибыль четырёх общих хронологических четвертей</h2><p>Границы общие для всех пар, по квантилям времени всех533 Entry; одинаковые timestamps не разделяются. Слева включительно, справа исключительно; даты ниже UTC,2026. Длительность интервалов различается: примерно равны количества Entry, а не календарные дни. Четвёртый интервал продлён до конца доступных цен, чтобы поздние исполнения также попадали в календарную диагностику. Квартальные основные результаты распределены <em>по времени Entry</em>: последующий TP/SL не обрезается границей четверти.</p>
{table(['Q','Общие даты UTC','N исходных','N B','Нет B-конфига','A все533, Net','A те же Entry, Net','B Net','B K/D','B WR'],quarter)}
<h2>4. Накопленный Net при одной замороженной конфигурации</h2><p>Верхний график сохраняет индекс всех533 сигналов. У B разрывы/серые отметки соответствуют25 Entry без подходящих коэффициентов; они не превращены в сделки с нулевой прибылью. Нижний график сравнивает A и B только на одних и тех же508 Entry. Это сумма модельных результатов в порядке Entry, а не equity исполнимого счёта.</p>
<img src="charts/cumulative.png" alt="Накопленный Net старого и нового замороженных наборов">
<h2>5. Где допустимая конфигурация не найдена</h2><p><strong>ADAUSDT и DOTUSDT.</strong> После основной сетки дополнительно проверены плотные геометрические/линейные оси и локальные уточнения. Ниже — только отвергнутые диагностические границы, не параметры B и не fallback. Максимальный Net может быть положительным при слишком редких победах; максимальный K/D может сопровождаться убытком.</p>
{table(['Пара','N','Исследовано клеток','Max Net без KD-фильтра','Его K/D','Его WR','Max K/D','Его Net'],reject_rows)}
<p>«Не найдено» относится к исследованным вариантам, не является математическим доказательством невозможности при любом вещественном kTP/kSL. Неудачные пары не удалялись из исходных данных; все533 сигнала входят в таблицы охвата и общий индекс графика.</p>
<h2>6. Насколько равномерна прибыль во времени?</h2>
<img src="charts/quarter_comparison.png" alt="Сопоставление четырёх периодов старого и нового наборов">
{table(['Набор','N','Прибыльных Q','Убыточных Q','Лучшая Q','Её доля общего Net','Худшая Q','Её Net','Без лучшей Q','Без3 лучших сделок'],distribution)}
<p>Новый B имеет3 прибыльных и1 убыточную четверть. Лучшая Q1 даёт40,37% итогового Net; без неё сохраняется498,77USDT. Без трёх лучших сделок остаётся804,29. Это не прибыль, целиком созданная одной четвертью или тремя сделками. Но значения337,66→310,21→197,79→−9,23 и средний Net показывают ухудшение по периодам. В Q4 K/D≈1,29 и WR≈56,39% всё ещё выше порогов, а Net уже отрицателен: частота выигрышей сама по себе не гарантирует прибыльность.</p>
{table(['Q','N B','TP/SL','K/D','WR','Net','Средний Net','DD Entry','Закрыто≤15','≤30','≤45','После45'],quarter_details)}
<div class="warn"><strong>Четверти — не out-of-sample.</strong> Все коэффициенты выбраны с использованием всех533 Entry, включая каждую из этих четвертей, и затем заморожены. Ни одной повторной оптимизации внутри Q не было. Распределение прошлой прибыли нельзя выдавать за независимое подтверждение будущей доходности; многократный перебор тысяч клеток повышает риск подгонки.</div>
<h2>7. Каждая пара по четырём периодам</h2>{table(['Пара','Q1 N/Net','Q2 N/Net','Q3 N/Net','Q4 N/Net'],pair_quarters)}
<p>N=0 означает отсутствие входов в этом интервале, а не нулевую доходность. NO_CONFIG означает наличие исходных Entry, но отсутствие допустимой политики B. Различие сохранено в CSV; у пустого интервала Net, WR и K/D не подставляются нулями.</p>
<img src="charts/pair_quarters.png" alt="Прибыль каждой пары в общих четвертях, со всеми N=0 и NO_CONFIG">
<h2>8. Календарная реализация прибыли, дни и недели</h2><p>Сделка может открыться в одной четверти, а закрыться в следующей. Для контроля ниже PnL также распределён по фактическому модельному времени Exit на тех же временных границах. При минутном источнике используется верхняя граница интервала события; точная дата близ границы может быть неопределённа. В основных квартальных таблицах, как задано разделением Entry, сохраняется полный результат когорты входов.</p>
{table(['Календарная Q','Закрытий A, общий subset','A Net','Закрытий B','B Net'],realized)}
<img src="charts/calendar_profit.png" alt="Реализованная модельная прибыль по дням и неделям">
<p>Доступно лишь несколько календарных недель, а не полноценная проверка различных рыночных режимов. Прибыльность каждого дня не требовалась.</p>
<h2>9. Старые и новые параметры на каждой паре</h2>{table(['Пара','N','K/D A','K/D B','WR A','WR B','Net A','Net B','Средний A','Средний B','DD A','DD B'],pair_compare)}
<p>Старый A загружен из результатов прошлого150bps-исследования без изменения коэффициентов или повторного подбора. Там использовалась цель очищенного Net; здесь — максимум полного Net после K/D-фильтра и более плотный поиск. Поэтому сравнение наборов не изолирует причинный эффект одного ограничения K/D. Повышение общего K/D с1,51 до1,82 на совпадающих508 входах сопровождается меньшим Net и почти такой же просадкой; K/D не заменяет оценку денежного риска.</p>
<h2>10. Дополнительная устойчивость и издержки</h2>{table(['Пара','Net без лучшей','Net без3','Топ-3/положит.прибыль','Net соседей±10%','Из8 проходят всё'],neighbor_rows)}
<p>Соседи рассчитаны без перенастройки по четвертям; отдельно указано, сколько из восьми сохраняют все обязательные условия. Потолок применяется к каждому новому расстоянию и после perturbation. Никакого требования TP&gt;SL или SL&gt;TP не вводилось.</p>
{table(['Пара B','Базовый Net','+1bp на сторону','K/D при+1','+2bps на сторону','K/D при+2'],stress)}
<p>Базовая модель неизменна:750USDT номинал,30маржа,25x; Maker3,6bps на входной номинал и3,6bps на выходной. Плечо повторно к PnL не применяется. Дополнительные издержки — стресс уже замороженного набора, не новая оптимизация. Net при закрытии включает обе комиссии; больше50% побед не гарантирует положительный результат при повышении расходов.</p>
<h2>11. Длительность и ограничение одновременных позиций</h2>{table(['Пара B','N','Закрыто≤15','≤30','≤45','После45','Медиана,мин','Макс.,ч'],duration)}
<p>Ни TIME30, ни TIME45, ни ограничение48ч не используются. Позиции продолжаются до первого TP/SL в пределах доступных данных. Невосстановимый последующий исход должен оставаться UNKNOWN; его нельзя заменить нулём или искусственным концом сделки. Все выбранные B-клетки имели известные исходы на всей выборке своей пары.</p>
{table(['Набор','Исходных Entry','Пик OPEN без лимита','Пик на пару','Принято при лимитах','Net принятых','K/D'],gate)}
<p>Проверка слотов принимает только доступные исторические Entry при одной OPEN на пару и глобальном лимите15; выход обрабатывается перед входом при совпадении времени, ID — tie-break. Для сравнения A на наборе B и B исходные508 одинаковы, но принятые355 и329 различаются из-за длительности. Это синтетическое расписание старых сигналов, не replay нового Scanner/WallTracker; полноценным backtest портфеля его называть нельзя. Drawdown в таблицах рассчитан по сумме Net в порядке Entry, без плавающих убытков.</p>
<h2>Методика, границы вывода и файлы</h2><p>В исследовании использованы те же533 Entry,515 архивных+18 новых, отбор0≤Entry−первый Point1&lt;600с,85 сохранённых frozen ATR и448 прежних причинных Entry-реконструкций. Цены и их конечные доступные даты не менялись:182 локальных проверенных архива Bybit и закрытые1m свечи, без повторных загрузок. Расстояния TP=min(kTP×ATR,Entry×150/10000), SL=kSL×ATR, прежнее Decimal/tick rounding с ограничением тика TP внутрь ceiling; плановый SL-убыток проверен с двумя комиссиями. Funding и ликвидация не моделируются; гэп реального исполнения может изменить денежный риск.</p>
<p>Первое касание и неразрешимая очередность учитываются прежним способом. При неопределённости выбран худший допустимый Net и число побед; даже эта нижняя граница обязана пройти K/D/Net. Все Entry пары должны иметь восстановленный итог — нельзя посчитать хороший K/D только по удобной части известных исходов. NO_ADMISSIBLE_CONFIG отделён от рыночного UNKNOWN. Квартальные границы вычислены только из timestamps; подбор не использует распределение квартальной прибыли как дополнительную цель.</p>
<p>Полного допустимого набора для всех15/533 в исследованных вариантах нет. Подходящий исторический набор для13/508 существует:836,43USDT,328 выигрышей против180 проигрышей, K/D≈1,82. Прибыль не ограничивается одной четвертью, но Q4 отрицательна и данные использованы для подбора. Применение этих коэффициентов к работающему боту не предлагается как доказанное улучшение.</p>
<p>Пройдены{test_count} тестов: все ограничения каждой выбранной пары, максимум Net среди подходящих клеток, неизменность старого A, общие квартальные границы, единый хеш параметров, сохранность533 Entry, N=0/NO_CONFIG, отсутствие TIME30 и будущего подбора внутри Q. Независимая сверка сырых CSV:{raw['n_cases']} случаев по15 парам. Девять рабочих файлов совпадают с исходными SHA256; код, TP/SL, TIME30, PostgreSQL, VPS, история и баланс не изменялись. Deployment/restart не выполнялись.</p>
<ul><li><a href="pair_configuration.csv">Все15 пар CSV</a> · <a href="pair_configuration.json">JSON</a> · <a href="B_frozen_parameters.json">Замороженные B-параметры, None у не прошедших пар</a> · <a href="A_frozen_parameters.json">Сохранённые A-параметры</a></li>
<li><a href="period_boundaries.json">Общие даты четырёх периодов</a> · <a href="period_comparison.csv">Все квартальные метрики A/B</a> · <a href="pair_periods.csv">Каждая пара по квартилям</a> · <a href="equity_sequence.csv">Все533 позиции индекса кривой</a></li>
<li><a href="daily_realized_Net.csv">Реализация по дням UTC</a> · <a href="weekly_realized_Net.csv">По неделям</a> · <a href="daily_Entry_cohorts.csv">По дням Entry</a> · <a href="neighbors_10pct.csv">±10%</a></li>
<li><a href="trade_outcomes.csv">Все сделки A/B с NO_CONFIG</a> · <a href="analysis.json">Полные метрики, распределение и OPEN</a> · <a href="selection_results.json">Результаты подбора и хеш заморозки</a> · <a href="rejected_frontiers.json">Отвергнутые диагностические границы ADA/DOT</a></li>
<li><a href="search_records.csv">Весь поиск и причины отказа</a> · <a href="protocol.json">Протокол</a> · <a href="raw_validation.json">Сверка с CSV</a> · <a href="tests.log">Тесты</a> · <a href="inputs.json">Исходные533 Entry</a></li></ul></html>'''
    doc=re.sub(r'(?<=[А-Яа-яёЁ])(?=\d)|(?<=\d)(?=[А-Яа-яёЁ])',' ',doc);(OUT/'report.html').write_text(doc,encoding='utf-8');print('Report generated; frozen policies; common-quarter analysis, no production changes.')
if __name__=='__main__':main()

from analyze import OUT,PRIOR,ROOT,read,save
import json,html
import pandas as pd,numpy as np
import matplotlib
matplotlib.use('Agg')
import matplotlib.pyplot as plt
def f(v):
    if v is None or pd.isna(v):return '—'
    if isinstance(v,str):return '∞' if v=='infinity' else html.escape(v)
    return f'{v:,.2f}'.replace(',',' ')
def table(df):return df.to_html(index=False,escape=False,border=0,na_rep='—',float_format=f)
def main():
    models=json.loads((OUT/'models.json').read_text());att=json.loads((OUT/'baseline_attribution.json').read_text());prot=json.loads((OUT/'protocol.json').read_text())
    pairs=pd.read_csv(OUT/'pair_parameters_and_periods.csv');q=pd.read_csv(OUT/'quarter_comparison.csv');base=pd.read_csv(OUT/'baseline_pair_quarters.csv');tr=pd.read_csv(OUT/'trade_results.csv');neighbors=pd.read_csv(OUT/'neighbors.csv');races=pd.read_csv(OUT/'fixed_ATR_races.csv');front=json.loads((OUT/'pair_feasibility.json').read_text());bound=read('period_boundaries.json')
    names={'baseline':'Исходная B','all_positive':'Все четверти > 0, максимум суммы','balanced':'Баланс четырёх четвертей','late4':'Максимум последней четверти','late2_balanced':'Баланс двух последних'}
    charts=OUT/'charts';charts.mkdir(exist_ok=True)
    fig,ax=plt.subplots(figsize=(11,5))
    x=np.arange(4);width=.16
    for j,(k,label) in enumerate(names.items()):
        z=q[q.model==k];ax.bar(x+(j-2)*width,z.Net,width,label=label)
    ax.axhline(0,color='black',lw=.8);ax.set_xticks(x,['Q1','Q2','Q3','Q4']);ax.set_ylabel('Net USDT');ax.legend(fontsize=8);fig.tight_layout();fig.savefig(charts/'quarter_models.png',dpi=150);plt.close(fig)
    fig,ax=plt.subplots(figsize=(11,5))
    for k,label in names.items():
        z=tr[tr.model==k].copy();z['at']=pd.to_datetime(z.opened_at,format='mixed',utc=True);z=z.sort_values(['at','id']);ax.plot(np.arange(len(z))+1,z.Net.cumsum(),label=label)
    ax.set_xlabel('Одинаковые 508 Entry, в хронологическом порядке');ax.set_ylabel('Накопленный Net USDT');ax.legend(fontsize=8);fig.tight_layout();fig.savefig(charts/'cumulative.png',dpi=150);plt.close(fig)
    fig,ax=plt.subplots(figsize=(11,5));z=base[base.quarter==4].sort_values('Net');ax.barh(z.symbol,z.Net,color=['#bb4444' if t<0 else '#37835c' for t in z.Net]);ax.axvline(0,color='black');ax.set_xlabel('Исходная B: Net Q4, USDT');fig.tight_layout();fig.savefig(charts/'late_pair_contribution.png',dpi=150);plt.close(fig)
    # Summary variants, exact same 13 pairs / 508 fixed Entry.
    overview=[]
    for k,m in models.items():
        if not m.get('selected'):continue
        t=m['total'];overview.append({'Вариант':names[k],'N':t['N'],'Net':t['Net'],'Q1':m['quarters'][0]['Net'],'Q2':m['quarters'][1]['Net'],'Q3':m['quarters'][2]['Net'],'Q4':m['quarters'][3]['Net'],'WR,%':100*t['WR'],'K/D':t['KD'],'Без топ-3':t['Net_without_top3'],'+1bps/сторону':t['Net_extra1bp_side']})
    ov=pd.DataFrame(overview)
    baseline=q[q.model=='baseline'][['quarter','N','Net','mean','WR','avg_win','avg_loss','breakeven_WR','gross','fees','median_ATR_bps','median_TP_bps','median_SL_bps','median_hold_min']].copy();baseline[['WR','breakeven_WR']]*=100
    baseline.columns=['Q','N','Net','Средний Net','WR,%','Сред.выигрыш','Сред.убыток','Безубыт.WR,%','Gross','Комиссии','Медиана ATR,bps','Медиана TP,bps','Медиана SL,bps','Удержание,мин']
    # Identical instrument mix diagnostic: only symbols with observations in both pooled early and late sets.
    bm=base[base.quarter==4].set_index('symbol');bp=base[base.quarter<4].groupby('symbol')[['Net','N']].sum();valid=[s for s in bp.index if bp.loc[s,'N']>0 and bm.loc[s,'N']>0]
    oldn=bp.loc[valid,'N'];newn=bm.loc[valid,'N'];oldmu=bp.loc[valid,'Net']/oldn;newmu=bm.loc[valid,'Net']/newn;w0=oldn/oldn.sum();w1=newn/newn.sum()
    mix=float(((w1-w0)*(oldmu+newmu)/2).sum());within=float(((w0+w1)/2*(newmu-oldmu)).sum());delta=float((w1*newmu).sum()-(w0*oldmu).sum())
    save('composition_decomposition.json',{'common_symbols':valid,'early_mean':float((w0*oldmu).sum()),'late_mean':float((w1*newmu).sum()),'delta':delta,'mix_effect':mix,'within_pair_effect':within})
    if 'full30_coverage' in races:races=races[races.full30_coverage]
    commonrace=races.groupby(['quarter','k'])[['favorable_by30','adverse_by30','favorable_first_by30','adverse_first_by30']].mean()*100
    csv=commonrace.reset_index();csv['N_30min_covered']=races.groupby(['quarter','k']).size().to_numpy();csv.to_csv(OUT/'race_summary.csv',index=False,encoding='utf-8-sig')
    metrics=[]
    for k in names:
        for g in models[k].get('quarters',[]):pass
        if k not in models or not models[k].get('selected'):continue
        z=q[q.model==k].copy();z['quarter']=z.quarter.map(lambda x:f'Q{x}');z['WR']*=100;z['model']=names[k];metrics.append(z)
    text='''<!doctype html><html lang="ru"><meta charset="utf-8"><title>False Breakout — падение прибыли и варианты TP/SL</title><style>body{font:15px/1.6 system-ui;color:#172d40;background:#f4f7fa;margin:28px;max-width:1750px}h1,h2{line-height:1.3}table{border-collapse:collapse;font-size:13px;width:100%;background:white}th,td{padding:9px;border-bottom:1px solid #dce5ed;text-align:right}th:first-child,td:first-child{text-align:left}th{background:#dce7f0}img{max-width:100%;background:white}.box{padding:18px;background:#fff2d6;border-left:5px solid #c58b22}.scroll{overflow-x:auto}code{background:#e5edf3}a{color:#165a9e}</style>'''
    text+='<h1>Почему у False Breakout снижается прибыль и какие TP/SL меняют картину</h1><p>14 декабря 2026 · только локальное исследование · те же исторические цены и Entry · комиссия 3,6+3,6 bps · TP≤150 bps · без TIME30/TIME45</p>'
    text+='<div class="box"><b>Основной вывод:</b> наблюдается ухудшение исторического результата к Q4, но четыре неодинаковых по длительности периода не доказывают систематическую деградацию стратегии. Здесь измеряется результат фиксированных исторических сигналов, а не текущего production-бота. Подбор специально по четвертям способен улучшить их задним числом; это не подтверждает будущую доходность.</div>'
    text+='<h2>1. Сравнение решений на одинаковых 508 Entry</h2><p>Сохраняются все прежние ограничения: K/D&gt;1 и Net&gt;0 для каждой из 13 допустимых пар на полной выборке, SL-убыток с комиссиями≤30 USDT, прибыльный TP после комиссии и cap 150 bps после округления. ADA (10 входов) и DOT (15) по-прежнему не имеют допустимой конфигурации в исследованной сетке. Результат 508 входов нельзя выдавать за решение для всех 533.</p><div class="scroll">'+table(ov)+'</div><img src="charts/quarter_models.png">'
    text+='<p><b>Что именно подбиралось:</b> «Все четверти &gt;0» максимизирует суммарный Net при прибыли портфеля каждой четверти≥0,01 USDT. «Баланс четырёх» максимизирует худший средний Net на вход, затем сумму. «Максимум последней» максимизирует Q4. «Баланс двух последних» максимизирует худший средний Net Q3/Q4, затем сумму. Условие положительности касается портфеля; оно не означает прибыль каждой отдельной пары в каждой четверти. Никакой адаптации параметров внутри варианта нет: один набор на все периоды.</p>'
    text+='<h2>2. Фактический механизм падения исходного результата</h2><div class="scroll">'+table(baseline)+'</div>'
    text+='<p>Прибыль на вход равна <code>p × W − (1−p) × L</code>, где W и L — средний положительный и абсолютный отрицательный Net уже после комиссий. Безубыточный WR равен <code>L/(W+L)</code>. Поэтому WR&gt;50% и K/D&gt;1 не гарантируют прибыль. Здесь число выигрышей снижается, а распределение их размера также меняется. Номинальные kTP/kSL не равны денежному reward/risk: влияют cap TP, tick size, ATR разных входов и комиссии.</p>'
    text+=f'<p>Q1–Q3 вместе против Q4: изменение среднего Net <b>{f(att["delta_mean"])} USDT/вход</b>. Точная симметричная декомпозиция: изменение частоты выигрыша <b>{f(att["win_rate_effect"])}</b>, размера выигрыша <b>{f(att["win_size_effect"])}</b>, размера убытка <b>{f(att["loss_size_effect"])}</b> USDT/вход. Это бухгалтерское разложение, а не доказанная причинная модель.</p>'
    text+=f'<p>Разложение на одинаковых парах отдельно от изменения их долей: общий сдвиг {f(delta)}, эффект состава {f(mix)}, ухудшение/улучшение внутри пар {f(within)} USDT/вход. Оно использует фактические веса Entry и симметричные средние; оно не устраняет различия направления, волатильности и качества конкретных сигналов.</p>'
    text+='<img src="charts/late_pair_contribution.png"><p>BTC и OP дали −78,83 USDT в Q4, остальные 11 допустимых пар вместе +69,60. Значит, проблема не одинакова для всех инструментов; один общий TP/SL не следует из этих результатов.</p>'
    directions=[];byid_early={r['id']:r for r in read('inputs.json')}
    for (period,side),z in tr[tr.model=='baseline'].groupby(['quarter','side']):directions.append({'Q':period,'Направление':side,'N':len(z),'Net':z.Net.sum(),'Средний Net':z.Net.mean(),'WR,%':100*(z.Net>0).mean()})
    pd.DataFrame(directions).to_csv(OUT/'baseline_directions.csv',index=False,encoding='utf-8-sig')
    text+='<h3>Ухудшение преимущественно в SHORT</h3>'+table(pd.DataFrame(directions))+'<p>В Q4 LONG дают +59,07 USDT на 46 входах, SHORT — −68,29 на 87. Доля SHORT выросла, а их WR упал с примерно 72–73% в Q1–Q3 до 54,02% в Q4. Следовательно, общий минус скрывает изменение результата одного направления, а не одинаковое ухудшение всех входов. Гипотеза — изменились условия для возврата после пробоя сопротивления, но тренд/режим рынка непосредственно здесь не восстановлен; отключать SHORT по этому результату было бы подгонкой по известной истории.</p>'
    text+='<p><b>Роль комиссии:</b> Q4 имеет +62,63 USDT валового результата и 71,86 USDT комиссий: после них −9,23. При среднем выигрыше 5,52 и убытке 7,30 USDT фактический WR 56,39% немного ниже безубыточных 56,93%. В Q2/Q3 медианный ATR выше и TP часто упирается в cap, тогда как SL продолжает масштабироваться: отношение расстояний ухудшается. В Q4 ATR снижается и выигрыши становятся меньше в долларах, но фиксированная комиссия с номинала почти не уменьшается. При этом Q1 тоже имел низкий ATR и был прибыльным: одной волатильностью всё объяснить нельзя.</p>'
    text+='<h2>3. Изменилось ли само движение после Entry</h2><p>Для одинакового окна 30 минут измерено, достигается ли благоприятное/неблагоприятное движение 0,5/1/2 ATR и какая сторона определённо достигается первой. Расчёт использует тот же причинно доступный ATR и путь цены; только определённые события с временем≤Entry+30 минут. Эти события не закрывают сделки. Проценты по входам с покрытием полного 30-минутного окна, в том числе когда ни одна сторона не достигнута; знаменатель указан. Определённое первое касание требует, чтобы верхняя граница времени события была раньше нижней границы возможного противоположного касания. Перекрывающиеся OHLC-интервалы не выдаются за известный порядок.</p><div class="scroll">'+table(csv)+'</div>'
    fq=csv[csv.k==1].set_index('quarter').favorable_first_by30
    text+=f'<p>Важное ограничение гипотезы о последовательной деградации входов: благоприятное 1 ATR определённо первым за 30 минут достигается в Q1 у {f(fq.loc[1])}% входов, в Q3 у {f(fq.loc[3])}%, а в Q4 снова у {f(fq.loc[4])}%. Следовательно, эта нормализованная мера не ухудшается монотонно вместе с квартальным Net. Прибыль зависит также от размера движения, выбранных барьеров, комиссий и времени ожидания. Нельзя считать найденную кривую доказательством неизбежного затухания сигнала.</p>'
    text+='<p>Из этой выборки можно установить, меняется ли последующее движение и цена его монетизации. Нельзя достоверно приписать падение конкретно Scanner, WallTracker, режиму рынка или статусам уровней без восстановления соответствующих признаков и полного потока сигналов. 85 ATR сохранены, 448 восстановлены причинно; часть исходных сценариев и торговых режимов различалась. Это потенциальные смешивающие факторы, а не установленные причины.</p>'
    src=pd.read_csv(OUT/'baseline_ATR_source_groups.csv');src=src[src.N>0][['quarter','source','N','Net','WR','median_ATR_bps']];src.WR*=100
    context=pd.read_csv(OUT/'baseline_context.csv');sens=pd.read_csv(OUT/'scenario_ATR_sensitivity.csv');sens['model']=sens.model.map(names)
    text+='<h3>Различие источников ATR и состава истории</h3>'+table(src)+'<p>В Q1–Q3 исходных 533 входов все ATR восстановлены на Entry. Q4 включает 85 сохранённых сценарных ATR и 49 восстановленных; после исключения ADA/DOT остаются 84 сохранённых и 49 восстановленных. На 84 сохранённых исходный набор B даёт +44,98 USDT, на 49 восстановленных −54,21. Это разные сделки и периоды, поэтому различие не доказывает ошибку реконструкции или причинность ATR. Но оно прямо опровергает отождествление всего минуса Q4 с убыточностью именно новой торговли с записанным frozen ATR.</p>'+table(context)
    text+='<p>Контроль без нового подбора: для 448 восстановленных ATR заменён с момента Entry на причинно рассчитанный момент создания сценария; сохранённые 85 не изменены. Коэффициенты всех пяти наборов зафиксированы. В таблице отдельно показаны незавершённые исходы, нарушение лимита риска или покрытия комиссий: такие случаи не превращаются в нулевой PnL и параметры не обрезаются ради красивого результата. Это чувствительность к определению ATR, не замена основной выборки и не новый backtest входов.</p><div class="scroll">'+table(sens)+'</div>'
    text+='<h2>4. Какие отношения TP к SL получаются</h2><p>kTP/kSL — отношение коэффициентов. Медиана actual TP/SL рассчитана по фактическим расстояниям после cap и tick rounding на всех входах пары. Восемь десятичных знаков сохраняются в CSV/JSON; количество знаков не означает такую точность оценки.</p>'
    for k in names:
        z=pairs[pairs.model==k].copy();z=z[['symbol','N','wins','losses','k_tp','k_sl','coefficient_TP_SL','median_actual_TP_SL','WR','Net','Q1','Q2','Q3','Q4']];z.WR*=100
        z['k_tp']=z.k_tp.map(lambda x:f'{x:.8f}'.rstrip('0').rstrip('.'));z['k_sl']=z.k_sl.map(lambda x:f'{x:.8f}'.rstrip('0').rstrip('.'))
        text+='<h3>'+names[k]+'</h3><div class="scroll">'+table(z)+'</div>'
    text+='<p>Единого отношения TP:SL не получилось. Например, у балансирующего набора BTC около 0,54, OP 1,39, AVAX 2,55, NEAR 0,095. Последнее означает маленький TP относительно широкого SL и 12 выигрышей без наблюдённых SL; это не подтверждает безопасность редкого большого убытка. LTC имеет всего 6 входов. Лимит планового SL-убытка проверен на исторических ATR, а не гарантирован для любой будущей волатильности. Cap TP также делает фактическое отношение у PEPE меньше отношения коэффициентов.</p>'
    text+='<h2>5. Насколько реально добиться прибыли каждой пары во всех четвертях</h2><p>Число допустимых ячеек сетки, имеющих положительный Net во всех четвертях, где у пары N&gt;0. Отсутствие наблюдений не считается успехом. Даже наличие такой ячейки — результат подбора по известным исходам, часто при единицах сделок. В найденном пуле BTC и OP не удаётся сделать прибыльными даже только в Q4 при сохранении полных условий K/D/Net: лучшие значения −6,24 и −6,08 USDT. Положительность портфеля достигается компенсацией другими инструментами.</p><div class="scroll">'+table(pd.DataFrame(front))+'</div>'
    text+='<h2>6. Устойчивость, ограничения и практический вывод</h2><img src="charts/cumulative.png"><p>На графике сумма результатов Entry по их времени, а не реальный баланс с одновременными позициями. Для всех вариантов один и тот же порядок 508 входов; размер позиции не реинвестируется. Модель не учитывает дополнительные пропуски входов при более длительных позициях и реальное проскальзывание. Продолжительность удержания и DD в таблицах относятся к этой модели; DD рассчитана в порядке Entry.</p>'
    ns=[]
    for k in names:
        if k=='baseline':continue
        z=neighbors[neighbors.model==k];valid=z[z.full_constraints];ns.append({'Вариант':names[k],'Соседей ±10%':len(z),'Проходят полные условия':len(valid),'Положительный Q4':int((valid.Q4>0).sum()),'Q4 медиана допустимых':valid.Q4.median(),'Q4 минимум допустимых':valid.Q4.min()})
    text+='<p>Соседние коэффициенты ±10% проверяются по одной паре за раз. Первая таблица описывает отдельные пары; полные исходы в neighbors.csv.</p>'+table(pd.DataFrame(ns))
    rng=np.random.default_rng(2026121401);joint=[]
    for k in names:
        if k=='baseline':continue
        zz=pairs[pairs.model==k];book=[]
        for r in zz.itertuples():
            n=neighbors[(neighbors.model==k)&(neighbors.symbol==r.symbol)]
            arr=n[['Q1','Q2','Q3','Q4']].fillna(0).to_numpy(dtype=float);ok=n.full_constraints.to_numpy(dtype=bool)
            arr=np.vstack([arr,np.nan_to_num([r.Q1,r.Q2,r.Q3,r.Q4],nan=0)]);ok=np.r_[ok,True];book.append((arr,ok))
        sums=np.zeros((5000,4));valid=np.ones(5000,dtype=bool)
        for arr,ok in book:
            picks=rng.integers(len(arr),size=5000);sums+=arr[picks];valid&=ok[picks]
        vv=np.zeros((5000,4))
        for arr,ok in book:
            available=arr[ok];vv+=available[rng.integers(len(available),size=5000)]
        joint.append({'Вариант':names[k],'Безусловных наборов':5000,'Полностью допустимых':int(valid.sum()),'Условно все Q>0,%':float(100*np.mean(np.all(vv>0,axis=1))),'Условно Q4>0,%':float(100*np.mean(vv[:,3]>0)),'Условно Q4 p05':float(np.quantile(vv[:,3],.05)),'Условно Q4 медиана':float(np.median(vv[:,3])),'Условно худшая Q p05':float(np.quantile(vv.min(axis=1),.05))})
    pd.DataFrame(joint).to_csv(OUT/'joint_perturbations.csv',index=False,encoding='utf-8-sig')
    text+='<p>Совместный тест: 5000 безусловных наборов, для каждой пары независимо выбирается одна из девяти комбинаций множителей 0,9/1/1,1; указано число полностью допустимых. Отдельно 5000 <b>условных</b> наборов выбираются только из сохраняющих все исторические ограничения соседей каждой пары (центр включён). Проценты прибыльности относятся к этому второму, условному тесту: он отбрасывает провалы и потому оптимистичен. N=0 даёт отсутствие вклада в портфельную сумму, а не наблюдавшуюся нулевую доходность. Это чувствительность на той же истории, не вероятность будущей прибыли; ±10% не учитывает неопределённость сигналов, ATR и цен исполнения.</p>'+table(pd.DataFrame(joint))
    text+='<p><b>Хрупкость формального решения:</b> вариант «все четверти &gt;0, максимум суммы» имеет Q4 +14,70 USDT, но при добавлении всего 1 bps комиссии на каждую сторону Q4 становится −5,25 USDT. Баланс четырёх четвертей сохраняет Q4 +94,96 USDT при том же стрессе. Частое нарушение исходных условий в безусловном тесте соседей означает, что даже ровный результат не даёт основания считать точные коэффициенты устойчивыми. Нельзя предлагать их как готовое производственное решение.</p>'
    controls=[];control_details={};byid={r['id']:r for r in read('inputs.json')}
    for k in names:
        z=tr[tr.model==k].copy();z['start']=z.id.map(lambda i:__import__('analyze').a.open_us(byid[i]));z=z.sort_values(['start','id']);active={};chosen=[]
        for r in z.itertuples():
            if active.get(r.symbol,-1)>r.start:continue
            chosen.append(r.id);active[r.symbol]=r.exit_us
        accepted=z[z.id.isin(chosen)]
        controls.append({'Вариант':names[k],'Принято':len(accepted),'Пропущено':len(z)-len(accepted),'Net':accepted.Net.sum(),**{'Q'+str(q):accepted[accepted.quarter==q].Net.sum() for q in range(1,5)}})
        control_details[k]={'accepted_ids':chosen,'Net':float(accepted.Net.sum())}
    save('one_open_control.json',control_details);pd.DataFrame(controls).to_csv(OUT/'one_open_control.csv',index=False,encoding='utf-8-sig')
    text+='<p>Синтетический контроль одной OPEN на пару: исторический Entry пропускается, если предыдущая принятая сделка той же пары ещё не завершена. Закрытие в тот же момент допускает новый Entry. При 13 парах лимит 15 автоматически не достигается. Это фильтр фиксированных сигналов, не воспроизведение Scanner/WallTracker и не полный backtest. Разное число принятых сигналов показано явно.</p>'+table(pd.DataFrame(controls))
    b=att['Q4_day_cluster_bootstrap'];text+=f'<p>Дневной bootstrap исходного Q4: {b["observed_days"]} наблюдаемых Entry-дней; диапазон 5–95% для пересобранной суммы [{f(b["p05"])}, {f(b["p95"])}] USDT. Это лишь чувствительность к наблюдавшимся дням, не доверительный интервал будущей прибыли; дни зависимы, календарные отрезки короткие.</p>'
    text+='<p><b>Решение на уровне исследования:</b> сравнивать балансирующий набор и набор с приоритетом последних периодов как гипотезы для будущих данных. Не искать отношение TP/SL, которое гарантирует прибыль каждой четверти. Увеличение TP может улучшить выплату, но уменьшить вероятность касания и увеличить удержание; расширение SL повышает WR ценой более тяжёлых редких потерь. Выбор должен опираться на Net, хвостовые убытки и устойчивость, а не только WR. Точные подобранные здесь параметры нельзя считать проверенными на новых данных.</p>'
    text+='<p>Следующий честный шаг: заранее зафиксировать один набор и критерии оценки, затем проверить новые сигналы либо провести причинный walk-forward с подбором только по завершённым прошлым сделкам и purge пересекающихся позиций. Эта работа такого независимого подтверждения не даёт. Работающий бот и его TIME30 не изменены; модели без TIME30 нельзя считать прогнозом его текущего результата.</p>'
    text+='<p>Технические проверки: 17 автоматических тестов, 19 независимых сверок новых выбранных исходов по исходным CSV-архивам для 13 допустимых пар. Проверены комиссии, tick cap, плановый SL-риск, одинаковые Entry, суммы четвертей, заморозка коэффициентов, дискретные цели оптимизации, N=0, контроль одной OPEN и неизменность рабочих файлов. Протоколы: tests.log и raw_validation.json.</p>'
    text+='<h2>7. Протокол и файлы</h2><p>Оптимизация дискретная по '+str(prot['candidate_count'])+' допустимым комбинациям для 13 пар: предыдущий пул дополнен независимыми множителями TP/SL от 0,6 до 1,4 с шагом 0,1 вокруг лучших по Q4, худшему среднему Q1–Q4 и худшему среднему Q3/Q4 для каждой пары. Дополнительные проверки записаны в refinement_records.csv. Это максимум в данном пуле, не непрерывный глобальный оптимум. Все четыре варианта используют будущие исходы относительно начала истории и сознательно являются in-sample. Положительные четверти могут быть созданы подгонкой. Отчёт не доказывает неизбежность последующего падения или исправление его на новых данных.</p>'
    text+='<p>Общие границы UTC: '+html.escape('; '.join(f'Q{g["period"]}: [{g["start_UTC"]}; {g["end_exclusive_UTC"]})' for g in bound))+'. Исходные N:133/133/133/134; допустимые N:118/126/131/133. Периоды равны примерно по числу входов, а не по календарной длительности. Прибыль распределена по Entry, закрытие не обрезается на границе четверти.</p>'
    for name in ['pair_parameters_and_periods.csv','quarter_comparison.csv','baseline_pair_quarters.csv','baseline_directions.csv','baseline_ATR_source_groups.csv','baseline_context.csv','scenario_ATR_sensitivity.csv','trade_results.csv','neighbors.csv','joint_perturbations.csv','one_open_control.csv','race_summary.csv','pair_feasibility.json','baseline_attribution.json','composition_decomposition.json','models.json','protocol.json','candidate_quarter_cube.json.gz','refinement_records.csv']:
        text+=f'<a href="{name}">{name}</a><br>'
    text+='<p>Всё выполнено локально на ранее сохранённых данных. Production PostgreSQL, VPS, рабочие файлы, настройки, баланс и история не изменялись. Никакого deployment/restart.</p></html>'
    (OUT/'report.html').write_text(text,encoding='utf-8');print(ov.to_string(index=False),flush=True)
if __name__=='__main__':main()

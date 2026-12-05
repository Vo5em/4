"""Package research results locally. Never connects to PostgreSQL or VPS."""
import csv,hashlib,importlib.metadata,subprocess,shutil,zipfile
from core import *


def export(name,rows):
    keys=list(dict.fromkeys(k for r in rows for k in r))
    with (OUT/name).open('w',encoding='utf-8-sig',newline='') as f:
        w=csv.DictWriter(f,fieldnames=keys);w.writeheader();w.writerows(rows)


def main():
    stats=read('statistics.json');facts=stats['facts'];ticks=read('tick_refinement.json');meta=read('metadata_audit.json')
    selected=read('selected_trades.json')
    for r in read('print_vs_ticker_cases.json'):
        if not any(x['id']==r['id'] for x in selected):selected.append({'id':r['id'],'why':'Архивный print раньше касается SL, затем бот закрывается в плюс; ticker ≠ public prints'})
    save('selected_trades.json',selected)
    tp=[]
    for r in ticks['by_pair']:
        c=r['summaries']['current']['test'];a=r['summaries'].get('frozen_training_center',{}).get('test',{})
        tp.append({'symbol':r['symbol'],'late_tick_test_n':c['n'],'actual_net_same_cohort':c['actual_net_same_cohort'],'current_print_replay_net_lower':c['lower_net'],'current_print_replay_net_upper':c['upper_net'],'frozen_training_center_net_lower':a.get('lower_net'),'frozen_training_center_net_upper':a.get('upper_net'),'new_values_or_ranges':'не установлены'})
    export('tp_sl_tick_by_pair.csv',tp);export('print_vs_ticker_cases.csv',read('print_vs_ticker_cases.json'))
    dictionary=read('data_dictionary.json');dictionary['tick_replay']='Public Bybit price-change prints, fixed recorded Entry; does not reproduce sampled bot ticker or alternative signals. Dec3 archive unavailable. No retuning; all24 original grids replayed.';save('data_dictionary.json',dictionary)
    summary=f'''Аудит False Breakout. Зафиксированный срез: 03.12.2026 11:34:59 UTC.
Рабочая cryptobase прочитана в READ ONLY; это не постоянно обновляемый дашборд.

За первые ровно 7 суток от сброса: 286 закрытий, Net +172.91 USDT.
За весь доступный период 7.571 суток: 323 закрытия, Net +117.65 USDT.
За последние скользящие 168 часов: Net +96.20 USDT — другой период.
Статусы на срезе: CLOSED 323, OPEN 1, PENDING 0, CANCELLED 37.
Cash 1117.37664871; оценка equity по последнему Last Price 1117.44306248.
Открытая ARB: Gross unrealized +0.3363, Net после обеих fees −0.2036 USDT.

Gross +292.07, комиссии закрытых 174.43, средний Net +0.3642 USDT,
медиана −2.8555, Win Rate 44.27%, Net PF 1.179.
95% двухдневный block-bootstrap CI ожидания: −0.464…+0.926 USDT/сделку.
Положительный результат НЕ доказывает устойчивое преимущество.
Cash max drawdown 79.81; минутная equity-proxy drawdown 94.25 USDT.
Это разные показатели; полноценной mark-price equity истории нет.

Резкий рост произошёл на пятые 24 часа от сброса: +129.86 USDT,
к концу дня 4 накоплено +24.44, дня 5 +154.30, дня 7 +172.91.
После первых 168 часов ещё 37 закрытий дали −55.26 USDT.

Пары, число CLOSED / фактический Net USDT:
'''
    for p in stats['groups']['symbol']:summary+=f"{p['symbol']}: {p['n']} / {p['net_usdt']:+.2f}\n"
    summary+='''
PEPE дал около 72% общей прибыли. Его исключение оставляет +33.23 USDT.
Консолидация: 81 вход / −32.27; сильное падение: 33 / +62.17;
сильный рост: 16 / −43.39; переходный режим: 193 / +131.14.
Простая гипотеза «флэт лучше любого тренда» не подтверждена.
Режим рассчитан до сценария; у 27 legacy явно отмечен PENDING fallback.
Пара, время и режим смешаны: причинный эффект фильтра не установлен.

Уровни: 296 CLOSED имеют все пять физических полей и scenario;
27 ранних планов не имеют снимка, их уровни не выдумывались.
129 входов формально BROKEN по текущей фазовой классификации: Net +3.90.
Это не автоматически 129 ошибок: ложный пробой сам предполагает crossing.
66 входов после трёх закрытий за уровнем дали −54.46, но поздние 23 из них
дали +3.70. Универсальный запрет не прошёл временную проверку.
У 22 доказана повторная активация неизменённого кластера.
Модель C не доказана лучшей; пример APT #49460 подробно разобран в каталоге.

Wall-level 0–3 / 3–5 / 5–8 / 8–13 bps: монотонного преимущества близости нет.
Scanner уже отобрал эти входы: без исходов отклонённых стен новый порог
не оптимизируется корректно. Полного исторического L2 нет.
Все наблюдённые PENDING→Entry короче 15 минут; реальный TTL 900 секунд.
Отсечение на 10 мин убирает 62 входа с суммарным +14.18 USDT.
Полный результат такого изменения неизвестен: архив отмен неполон.

TP/SL исследованы ОТДЕЛЬНО для всех 15 пар, с учётом их текущих значений,
MFE/MAE, удержания, ATR, комиссий и соседних настроек. 12 индивидуальных
сочетаний + 3 общих контроля + 9 ATR-контролей на пару.
Граница training/test задана по времени, training очищен 24-часовым purge.
Дополнительный as-of test сохраняет недавние убыточные и цензурированные
случаи. Проверены режимные срезы и 6-часовая чувствительность.
Новые точные значения и устойчивые производственные диапазоны TP/SL
НЕ УСТАНОВЛЕНЫ ни для одной пары. Это не требование одинаковых параметров:
данных пока недостаточно, а улучшения training часто не переносятся далее.

Дополнение по тикам: 90 публичных дневных архивов, 31 975 902 prints.
Архив за 3 декабря ещё недоступен. Все исходные 24 варианта на пару
проверены на доступной части; центры не подбирались заново на test.
На 292 одинаковых bracket-входах actual Net +159.98 против +121.99 USDT
в условной модели первого биржевого print. В четырёх случаях краткое
первое касание SL (около 3–24 ms) не соответствует позднему прибыльному
virtual close; ticker движка наблюдается дискретно, это другой price feed.
Не называем first-print replay точным воспроизведением бота/реальной очереди.
BTC, PEPE и ARB: выбранные ранние центры хуже current на поздних prints.
SUI: улучшение на четырёх случаях не обосновывает новую настройку.

Комиссии на тех же Bybit fills: actual Net +117.65;
OKX Maker/Maker 4 bps сценарий +195.17; Maker/Taker 7 bps +122.49;
Taker/Taker 10 bps +49.81. MT7 +3 bps slippage на каждую сторону: −22.87.
Личный тариф OKX неизвестен. 4 bps — заданный сценарий, не установленный факт.
Funding rates получены из публичных API, суммы только proxy по Bybit Close;
виртуальный движок funding не списывал. Очередь и fill probability неизвестны.

Реальный счёт: НЕ ГОТОВ. Нет live-order adapter, exchange protective orders,
проверенного fill/partial/reject контура, daily loss stop и доказанного edge.
До 9 OPEN, средняя межпарная 5m корреляция около 0.76; сделки зависимы.
Ни новый max OPEN, ни фильтры режима/уровня, ни Scanner/P1/P2 не применялись.

Единственная правка рабочего исходного кода: локально убран показатель
«Профит за 7 дней» из трёх представлений app/admin.py; формулы сохранены.
Проверки: 23 UI, 238 существующих unit tests (1 skip), 10 research tests;
646 графиков каталога проверены функционально, научные графики осмотрены.
Deployment, restart, миграции, запись в production и реальные ордера
НЕ ВЫПОЛНЯЛИСЬ. Отчёт не изменял сделки, баланс или торговые настройки.

Открыть report.html; все 323 карточки — catalog.html; сводные траектории —
gallery.html; 15-парная таблица/ограничения — optimization.html;
издержки — fees.html; компоненты реального контура — readiness.html.
Машинные источники/CSV/JSON и README.txt находятся рядом.
'''
    (OUT/'summary_ru.txt').write_text(summary,encoding='utf-8')
    readme='''НЕЗАВИСИМЫЙ АУДИТ. 03.12.2026. СРЕЗ 11:34:59 UTC.

Начните с report.html. HTML открываются локально, backend/БД не нужны.
catalog.html содержит все 323 карточки и работает без сети. Ссылки на
TradingView/официальные источники потребуют сеть. SVG/PNG графики рядом.
Фильтры каталога: ID, пара, side, результат, качество уровня, режим.
Срез знания скрывает будущие свечи/линии; отображаемые pivot — реконструкция
исходного snapshot. 27 неизвестных legacy-снимков не заполнены задним числом.
selected_trades.json и print_vs_ticker_cases.csv — показательные случаи.

ПРОИСХОЖДЕНИЕ
database_snapshot*.json: один repeatable-read READ ONLY production snapshot.
identity, schema, source hashes, конфиги, сырые сделки сохранены вместе.
operational_checks.json: отдельный READ ONLY запрос индексов/retention.
metadata_audit.json: JSON null отличается от SQL NULL; точное историческое
время deployment не установлено, есть наблюдаемые границы записей.
Старые сделки не изменены; financial comparison со 158 прежними CLOSED
не выявил изменений. Настройки 15 пар совпали с reset baseline.
Текущий source не доказывает неизменность всего build за семь суток.

candle_manifest.json: 30 непрерывных серий 1m/5m с SHA256/источниками.
tick_manifest.json: 90 дневных Bybit trade archives, gzip CRC до EOF,
исходные SHA256, timestamp bounds и хеши фильтрованных price-change npz.
ticks/*.csv.gz: сырые архивы остаются локально, исключены из компактного ZIP.
ticks/*.npz включены в ZIP. Последовательные одинаковые цены удалены,
сохранён первый timestamp изменения — порядок первого касания сохраняется.
Данные сохранены только в исходных Entry→24h окнах; это не полный market tape.
В пределах одной millisecond допускается несколько последовательных prints.
Не интерполировались тики, стакан, mark price, очередь или пропущенные дни.
Публичный архив 03.12 ещё отдавал 404; поздние входы остаются в 1m as-of тесте.

ФАЙЛЫ
statistics.json: финансовая статистика, группы, фактическое состояние.
cash_ledger.json: fees/settlement с полной временной точностью.
equity_minute_proxy.json.gz: отдельно маркированная оценка, не exchange equity.
closed_trades.csv / trades_enriched.json: DB facts и именованные расчёты.
configuration_snapshot.json: действующие 15 индивидуальных настроек.
level_audit.json: причинные pivot/phase проверки каждого доступного snapshot.
diagnostics.json / hypotheses.json: стены, времена, режимы, временные срезы.
protocol.json: правила исходной сетки, purge, цензурирование, комиссии.
tp_sl_optimization.json: вся минутная сетка и результаты каждой пары.
tp_sl_asof_holdout.json: все доступные поздние исходы, без скрытого удаления.
tp_sl_regime_slices.json: режимные train/test срезы, без подбора по test.
tick_refinement.json / tick_replay_records.json.gz: все те же 24 варианта
на архивной части; frozen training-center, без нового поиска по holdout.
tp_sl_by_pair.csv и tp_sl_tick_by_pair.csv: отдельные сравнения всех 15 пар.
fee_scenarios.json / funding_sensitivity.json: cost scenarios и данные funding.
recommendations.csv/json: по каждому аспекту текущее/предложение/N/holdout/
частота/уверенность/недостающие данные/пределы проверяемости.
data_dictionary.json: единицы, null, различие proxy и фактов.
source_reference/: копии исходников для ревью, НЕ пакет для deployment.
authorized_ui_change.patch: только удаление weekly-profit UI и тесты.

ПОВТОРЕНИЕ В ИСХОДНОМ WORKSPACE
Для просмотрa/проверки результатов доступ к VPS не нужен.
Среда scientific Python описана в analysis_environment.json.
Все следующие скрипты работают с локальным snapshot и публичными файлами:
analyze.py → level_audit.py → optimize_exits.py → asof_exits.py → hypotheses.py
→ supplement.py → exit_regime_slices.py → tick_refinement.py → catalog.py
→ build_reports.py → validate_analysis.py → finalize_outputs.py.
funding_sensitivity.py/fetch_market.py обращаются только к публичному market API;
готовые ответы сохранены. tick_refinement.py переиспользует готовые npz,
а недостающие архивы скачивает с public.bybit.com. Без нового сетевого запроса
можно импортировать tick_refinement.analyze() отдельно.
При изменении входных Entry/окон нельзя переиспользовать урезанные npz!
Для перекомпоновки только текста: build_reports.py --text-only.
Для frontend-проверки: Node check_catalog.cjs (minimal DOM, не screenshot).
Для UI-тестов в корне workspace: python -m unittest tests.test_admin_scaling -q.
Итог research_tests_log.txt: 10 OK; core_tests_log.txt: 238 / 1 skip / OK.
Mock DB errors внутри core_tests_log — намеренные тесты, не запросы в production.

core.py переиспользует чистые функции study.py из normalization_2026-11-30;
level_audit.py — clusters/swing_candidates из strict_levels_2026-11-30,
и чистые script.level_phase / trade_levels. Старые исследования не изменены.
Для повторения в другом checkout сохраните ту же структуру или настройте
импорты на source_reference. ZIP предназначен прежде всего для автономного
чтения/ревью результатов; служебное окружение venv в него не включено.

capture_readonly.py и operational_readonly.py не нужны для повторного расчёта:
они обращаются к production по SSH и создают НОВЫЙ срез при явном запуске.
Не запускайте их ради просмотра старого отчёта. Никакие .env/API-ключи/
SSH private keys в отчёт не включены. Snapshot содержит приватную историю
бота и настройки; это локальный исследовательский архив пользователя.

ЦЕЛОСТНОСТЬ
artifact_manifest.json содержит SHA256 всех включённых файлов, кроме самого
manifest и ZIP. bundle_receipt.json содержит размер/CRC-test/SHA256 ZIP.
Из ZIP исключены raw tick csv.gz, features caches, __pycache__, .part и ZIP.
Ничто из source_reference не следует копировать на VPS без отдельного ревью.
'''
    (OUT/'README.txt').write_text(readme,encoding='utf-8')
    (OUT/'.gitignore').write_text('__pycache__/\nfeatures_*.pkl.gz\nticks/*.csv.gz\nticks/*.part\n*.zip\n',encoding='utf-8')
    for folder in ['script','database','app']:
        for src in (ROOT/folder).glob('*.py'):
            target=OUT/'source_reference'/folder/src.name;target.parent.mkdir(parents=True,exist_ok=True);shutil.copyfile(src,target)
    for src in [ROOT/'config.py',PRIOR/'study.py',OUT.parent/'strict_levels_2026-11-30'/'experiment.py']:
        shutil.copyfile(src,OUT/'source_reference'/src.name)
    diff=subprocess.check_output(['git','diff','--','app/admin.py','tests/test_admin_scaling.py'],cwd=ROOT)
    (OUT/'authorized_ui_change.patch').write_bytes(diff)
    files=[]
    for p in sorted(OUT.rglob('*')):
        if not p.is_file() or '__pycache__' in p.parts or p.suffix in ['.zip','.part'] or p.name.startswith('features_') or p.name in ['artifact_manifest.json','bundle_receipt.json']:continue
        if p.parent.name=='ticks' and p.name.endswith('.csv.gz'):continue
        files.append(p)
    manifest=[{'path':str(p.relative_to(OUT)).replace('\\','/'),'bytes':p.stat().st_size,'sha256':hashlib.sha256(p.read_bytes()).hexdigest()} for p in files]
    save('artifact_manifest.json',{'snapshot_utc':facts['snapshot']['snapshot_at'],'files':manifest,'excluded':'raw tick archives, regenerable features caches, pycache, zip and receipt'});files.append(OUT/'artifact_manifest.json')
    zpath=OUT/'audit_bundle.zip'
    with zipfile.ZipFile(zpath,'w',zipfile.ZIP_DEFLATED,compresslevel=6) as z:
        for p in files:z.write(p,OUT.name+'/'+str(p.relative_to(OUT)))
    with zipfile.ZipFile(zpath) as z:bad=z.testzip();n=len(z.infolist())
    if bad:raise ValueError('ZIP CRC failed: '+bad)
    save('bundle_receipt.json',{'path':str(zpath),'bytes':zpath.stat().st_size,'sha256':hashlib.sha256(zpath.read_bytes()).hexdigest(),'zip_crc_test':'PASS','members':n,'raw_tick_sources_retained_locally':True})
    print(read('bundle_receipt.json'))


if __name__=='__main__':main()

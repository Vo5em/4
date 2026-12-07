"""Package the frozen local research only; no network or production operations."""
from pathlib import Path
from datetime import datetime, timezone
import json, hashlib, platform, sys, shutil, zipfile, re
from importlib.metadata import version
from html.parser import HTMLParser
from urllib.parse import urlparse, unquote

OUT=Path(__file__).resolve().parent
ROOT=OUT.parents[1]

SUMMARY='''Аудит качества сигналов False Breakout — 06.12.2026
Срез PostgreSQL: 05.12.2026 23:57:38 UTC / 06.12.2026 02:57:38 МСК.
Это фиксированный срез, а не текущие показатели продолжающего работать бота.

1. Почему новая серия убыточна?
54 закрытые сделки: 14 побед, 40 поражений, WR 25,93%, Net −76,32816403 USDT,
Profit Factor 0,459; gross −47,16839794 и комиссии 29,15976613 USDT.
Первые 46 закрытий подтверждают исходное наблюдение: 12/34, Net −65,93481919.
Убыточна уже валовая торговля; комиссия усугубляет результат.
Единственная доказанная причина ухудшения не установлена. Ухудшение началось
до обновления: дополнительные 289 старых закрытий дали −44,33076225 USDT.
В новой серии 51/54 входа ещё находятся по пробитую сторону исторического
уровня, хотя возврат к Point 1 состоялся. Сам по себе быстрый возврат к стене
не доказывает отбой от исторического уровня. Однако отбор только уже
вернувшихся за уровень тоже не подтверждён: осталось 3 сделки, все убыточны.
Сравнение с полным старым периодом показывает иной масштаб колебаний,
но у BTC ATR в те же часы непосредственно предыдущего дня уже был 73,9 bps
против новых 81,6 bps. Нельзя приписывать весь рост волатильности моменту
обновления. ADX/ER не подтверждают общее усиление направленного тренда.
BTC и XRP дают около 59% потерь; короткая выборка не обосновывает отключение пар.

2. Правильно ли работает ограничение 600 секунд?
Да в проверенном коде, тестах и наблюдённых открытиях. Возраст от первого P1
до Entry 22,541932–581,394129 секунды, нарушений среди 54 открытий нет.
Код VPS совпадает с локальным commit 1b6ba9a05f9b7111495b451e369cd04147e8421c.
Таймер сохраняется при переходах/рестарте; перед Entry есть повторная проверка.
Видно не менее 292 уникальных timeout-сценариев, а не полное число за период:
ротированные журналы покрывают лишь последние ~3 часа. По сохранённым
сценариям значение 600 непосредственно подтверждено у 14 пар; ADA включена,
но сохранённых сценариев для неё нет. Общая ветка кода едина для 15 пар.
Без полного прежнего L2/ticker-потока нельзя узнать, сколько предотвращённых
входов оказалось бы прибыльными, или доказать причинный эффект фильтра.

3. Какие признаки связаны с качеством сигнала?
Обращают внимание нормализованная геометрия P1/P2 и SL относительно ATR,
возврат именно за исторический уровень, повторные стены одного рыночного
эпизода, фаза уровня и возраст сигнала. Это исследовательские связи,
а не подтверждённые прогнозные правила. 12/54 уровня формально BROKEN
при повторной оценке на Entry дали −22,35 USDT, но в старой быстрой выборке
такие случаи были прибыльны. Возраст и повторные эпизоды смешивают эффекты.
Рост Wall Ratio/объёма в объединённых данных почти исчезает внутри пар.
Все 54 цены уровня воспроизводятся по доступным тогда закрытым свечам;
все пять физических полей уровня и scenario metadata присутствуют.
Это подтверждает сохранность и воспроизведение алгоритма, не рыночное
качество уровня. Исходная STABLE-стена завершила lifecycle до PENDING во
всех новых закрытых сделках; по текущей логике это допускается. Существование
другой стены в ту же секунду по агрегированным снимкам не устанавливается.

4. Есть ли обоснованный кандидат на изменение?
Для немедленного применения — нет. Все 15 заранее ограниченных вариантов
остались убыточны на новой серии. Distance ≤8 bps: 36 сделок, −52,89 USDT,
среднее хуже baseline: сокращение суммарного убытка объясняется частотой.
Scoring обучен на старых 119 сделках, не подогнан под новые; прогноз 64,6%
побед против фактических 25,9%, поэтому production-фильтр из него не готов.
Приоритет будущего shadow-теста: значимость P1/P2 относительно текущего ATR
вместе с подтверждением возврата. Post-hoc геометрический отбор оставляет
лишь 3/54 сделки и не является независимым доказательством улучшения.
Новые точные пороги, TP/SL и более короткий таймер не рекомендуются.

5. Какие данные нужны для надёжной адаптации?
Несколько будущих независимых недель и режимов; frozen pre-entry признаки
и их время доступности; единый code/config hash; ограниченная выборка
отказов с известной вероятностью включения; компактные почасовые счётчики
причин; короткий сжатый L2/ticker ring-buffer для выбранных эпизодов.
Не требуется массовая таблица сотен тысяч отменённых сценариев PostgreSQL.
MFE/MAE и будущие свечи — только результаты/labels, не признаки решения.

Приоритеты и уверенность:
P0, высокая: сохранить рабочие параметры и baseline, не вводить gate по
этой короткой серии. Данных недостаточно для доказанного улучшения.
P1, высокая в необходимости измерения: согласовать компактный сбор причин
и pre-entry качества; в этом исследовании он не внедрён.
P2, средняя как исследовательская гипотеза: будущий shadow-тест нормализованной
геометрии/подтверждения на одинаковых периодах с ограничением потери частоты.
P3, низкая для немедленного применения: переобучение scoring/индивидуальных
порогов; отложить до достаточной истории и проверки калибровки вне времени.

Производственная БД использовалась только для чтения. Рабочий код, параметры,
баланс, сделки и состояние бота не менялись; deployment/restart не выполнялись.
Локально: 9 исследовательских проверок успешно; 397 тестов кода —
394 успешных, 3 PostgreSQL opt-in пропущены. Это не новый интеграционный
тест на рабочей PostgreSQL. Каталог проверен minimal-DOM Node: 54 сделки,
108 SVG-графиков; это функциональная проверка, не browser screenshot-тест.
'''

README='''Материалы исследования False Breakout, 06.12.2026

Начните с report.html или summary_ru.txt. Все HTML открываются локально,
без сервера. Для переходов и изображений сохраните структуру каталога.
catalog.html содержит все 54 закрытые сделки фиксированного среза,
интерактивные графики 1m/5m, уровни, P1/P2, Entry, TP/SL, TradingView links.
gallery.html — статический обзор всех 54 сделок, не замена каталогу.
comparison.html — старые/новые когорты, 15 пар, рынок и настройки.
lifecycle.html — фактические времена и аудит 600-секундного ограничения.
filters.html — 15 зарегистрированных вариантов и отдельно post-hoc диагностика.
adaptive.html — модели A/B/C, ограничения и план будущего shadow-исследования.

CSV: new_trades.csv — 54 закрытия; lifecycle.csv — все 136 сохранённых строк
на срезе (54 CLOSED, 74 CANCELLED, 8 PENDING, 0 OPEN); pair_comparison.csv —
все 15 пар; filter_comparison.csv — исходная/отобранная экономика;
geometry_scales.csv, episode_examples.csv, future_path_labels.csv — диагностика.
Метки будущей траектории не являются допустимыми признаками до Entry.
data_dictionary.json объясняет происхождение и единицы полей.

Источники: database_snapshot_*.json — единый repeatable-read read-only срез
cryptobase; source_reference — прочитанный код VPS, не приложение для запуска;
journals — ограниченные ранее существовавшие ротированные журналы;
candles — публичные Bybit candles, SHA и интервалы в candle_manifest.json;
inputs — неизменённые копии старых локальных снимков/receipt и исследовательских
helpers для аудита происхождения. backup_manifest — JSON-манифест со старыми
строками, НЕ полноценная резервная копия pg_dump для восстановления БД.
Данные частные; архив не предназначен для публичной публикации.

Воспроизводимость в исходном workspace:
research/level_audit_2026-11-29/analysis_env/Scripts/python.exe — Python с
numpy/pandas/scipy/matplotlib/requests/findiff; версии analysis_environment.json.
Скрипты используют существующие чистые helpers из normalization_2026-11-30,
strict_levels_2026-11-30 и script/level_phase.py. Их копии/хэши приложены
в inputs; полная автономная среда Python в архив не включена.
Из корня проекта тем же Python последовательно запускаются:
analyze_quality.py → level_audit.py → market_context.py → diagnostics.py →
supplement.py → episodes.py → catalog.py → build_reports.py → validate_research.py.
Полные пути скриптов: research/signal_quality_2026-12-06/<имя>.
build_reports.py --text-only повторно создаёт HTML без отрисовки scientific figures.
check_catalog.cjs запускается Node; functional-test result interactive_validation.json.
code_tests_log.txt фиксирует локальные тесты рабочего кода, не его изменение.
research_tests_log.txt — независимые проверки этого исследования.
НЕ запускайте capture_readonly.py/fetch_market.py для воспроизведения старого
среза: они получают уже другой момент данных; сохранённого ввода достаточно.
НЕ запускайте source_reference как бота.

В архив не входят Python env, pickle-кэши признаков, __pycache__, тестовые
runtime logs, .env, пароли, SSH-ключи и гигабайтные старые архивы prints.
Открытый дневной prints archive для новой серии был недоступен (HTTP404),
см. print_archive_probe.json. Нельзя восстановить из OHLC полный L2,
точный порядок цен внутри свечи или альтернативные открытия стратегии.
manifest.json содержит SHA256 файлов; bundle_receipt.json — размер/SHA256
ZIP и результат проверки CRC. Счётчики относятся только к зафиксированному
срезу; бот мог совершить новые сделки после него.

Ограничения интерпретации:
Новая серия — один день и зависимые рыночные эпизоды; пользователь заранее
сообщил её плохой агрегированный результат. Старые данные уже многократно
исследовались. Old-later не является новым нетронутым holdout. Отбор из
совершённых сделок — не replay альтернативной стратегии и не учитывает
изменение конфликтов одной OPEN-позиции, времени и цены альтернативного Entry.
Отсутствующие уровни старых строк не восстанавливались по текущему Trendln.
Производственная БД, код, настройки и работа бота не изменялись.
'''

class Links(HTMLParser):
    def __init__(self):super().__init__();self.refs=[]
    def handle_starttag(self,tag,attrs):
        for key,value in attrs:
            if key in ['href','src'] and value:self.refs.append(value)

def write(name,obj):
    (OUT/name).write_text(json.dumps(obj,ensure_ascii=False,indent=2,allow_nan=False),encoding='utf-8')

def main():
    (OUT/'summary_ru.txt').write_text(SUMMARY,encoding='utf-8')
    (OUT/'README.txt').write_text(README,encoding='utf-8')
    (OUT/'.gitignore').write_text('__pycache__/\nfeatures_*.pkl.gz\nlogs/\n*.zip\n',encoding='utf-8')
    inp=OUT/'inputs';inp.mkdir(exist_ok=True)
    paths=['research/audit7d_2026-12-03/database_snapshot_20261203T113502Z.json',
           'research/reset_2026-12-05/backup_manifest.json','research/reset_2026-12-05/execution_receipt.json',
           'research/normalization_2026-11-30/study.py','research/strict_levels_2026-11-30/experiment.py','script/level_phase.py']
    source_inputs=[]
    for path in paths:
        src=ROOT/path;dest=inp/path.replace('/','__');shutil.copyfile(src,dest)
        source_inputs.append({'workspace_path':path,'packaged_path':str(dest.relative_to(OUT)),'sha256':hashlib.sha256(dest.read_bytes()).hexdigest()})
    write('input_sources.json',source_inputs)
    write('analysis_environment.json',{'python':sys.version,'platform':platform.platform(),'libraries':{p:version(p) for p in ['numpy','pandas','scipy','matplotlib','requests','findiff']},'captured_at_utc':datetime.now(timezone.utc).isoformat(),'note':'Analysis runtime, not production environment. Frozen data snapshot time is separately recorded.'})
    write('data_dictionary.json',{
      'units':{'price':'USDT per base unit','bps':'1 bps = 0.01%; return fields named returnN use log return ×10000','*_ms':'Unix milliseconds UTC; truncated timestamps are not exact timer evidence','*_seconds_exact':'computed from original full-resolution UTC timestamps','ATR14':'Wilder ATR14 from last closed 5m bar, expressed in bps','decision_ATR14':'same indicator at Entry decision, not scenario creation','wall_notional_usdt':'database wall_size is already USDT notional, not base coin quantity'},
      'origins':{'direct_database':['id','signal_id','symbol','side','status','created_at','opened_at','closed_at','entry_plan','entry_fill','exit_fill','tp_price','sl_price','tp_bps','sl_bps','stake_usdt','leverage','net_usdt','fees_usdt','wall_price','wall_notional_usdt','wall_ratio','wall_level_bps','level_price','level_type','level_status','level_detected_at','point1','point2','point1_ms','point2_ms','mfe_bps_db','mae_bps_db','saved_p1_limit_seconds','saved_p1_deadline'],
                 'derived_from_database':['gross_formula_difference','net_accounting_difference','duration_minutes','p1_to_entry_seconds_exact','pending_wait_minutes','wall_age_at_scenario_seconds','wall_lifecycle_ended_before_pending','entry_outside_level'],
                 'causal_candle_features':'ATR/ADX/ER/return/regime/decision_/penetration_preentry_closed1m fields use only closed candles available at the named scenario/decision anchor',
                 'retrospective_only':'market_*mfe/mae, future_path_labels and CLOSED outcome use later data; never score predictors',
                 'reconstructed_level_status':'hypothetical_level_status_at_entry and formal_broken are re-evaluations using causal candles, NOT the saved ACTIVE status or a live gate the bot applied',
                 'learned':'score_probability_* and score_expected_net_* use frozen old119 training; no retraining on target'},
      'warnings':['status remains the actual virtual_trade lifecycle; hypothetical_level_status_at_entry is separate.','snapshot_complete checks four core level fields; historical_level_detected_at independently checked non-null for all54 in validation.','wall_age inferred from wall_id is approximate; wall_lifecycle_ended does not prove no other wall existed at same price.','market_fullminute excludes boundary partial candles; covering includes future parts of boundary candles and is diagnostic only.','MFE/MAE saved in metadata refer to ticker samples processed by bot; OHLC extrema are distinct estimates.','Formal BROKEN at Entry does not rewrite saved ACTIVE at initial admission.','Old missing lifecycle flag is unknown, not evidence that wall remained alive.']})
    missing=[];htmls=list(OUT.glob('*.html'))
    for html in htmls:
        parser=Links();parser.feed(html.read_text(encoding='utf-8'))
        for ref in parser.refs:
            u=urlparse(ref)
            if u.scheme or u.netloc or not u.path:continue
            if not (html.parent/unquote(u.path)).exists():missing.append({'page':html.name,'ref':ref})
    assert not missing,missing
    rows=json.loads((OUT/'trades_enriched.json').read_text(encoding='utf-8'))['closed']
    assert len(rows)==54 and all(r['status']=='closed' for r in rows)
    write('artifact_validation.json',{'passed':True,'html_pages':len(htmls),'missing_local_links':missing,'catalog_closed_trades':len(rows),'enriched_status_matches_closed':True,'visual_qa':'Scientific figures and overview pages inspected separately; minimal DOM is not browser visual test.'})
    excluded={'__pycache__','logs'}
    files=[p for p in OUT.rglob('*') if p.is_file() and not excluded.intersection(p.relative_to(OUT).parts) and not p.name.startswith('features_') and p.suffix not in ['.zip','.pyc'] and p.name not in ['manifest.json','bundle_receipt.json']]
    write('manifest.json',{'files':[{'path':p.relative_to(OUT).as_posix(),'bytes':p.stat().st_size,'sha256':hashlib.sha256(p.read_bytes()).hexdigest()} for p in sorted(files)],'note':'Local research artifact manifest; not production backup.'})
    files.append(OUT/'manifest.json');dest=OUT/'signal_quality_bundle.zip'
    with zipfile.ZipFile(dest,'w',compression=zipfile.ZIP_DEFLATED,compresslevel=6) as z:
        for path in sorted(files):z.write(path,arcname=path.relative_to(OUT).as_posix())
    with zipfile.ZipFile(dest) as z:
        bad=z.testzip();assert bad is None,bad;count=len(z.namelist())
    receipt={'archive':dest.name,'bytes':dest.stat().st_size,'sha256':hashlib.sha256(dest.read_bytes()).hexdigest(),'CRC_test':'PASS','members':count,'production_changed':False}
    write('bundle_receipt.json',receipt);print(json.dumps(receipt))

if __name__=='__main__':main()

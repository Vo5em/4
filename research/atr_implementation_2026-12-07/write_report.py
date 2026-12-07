"""Final local implementation report and review bundle, no deployment."""
from pathlib import Path
import json,html,hashlib,zipfile,subprocess,re
ROOT=Path(__file__).resolve().parents[2];OUT=Path(__file__).resolve().parent
def load(n):return json.loads((OUT/n).read_text(encoding='utf-8-sig'))
def main():
    config=json.loads((ROOT/'script/false_breakout_atr_reference.json').read_text())
    patch=load('patch_verification.json');pg=load('postgres_receipt.json');drain=load('drain_verification.json')
    results=(OUT/'full_postgres_suite.txt').read_text(encoding='utf-8-sig')
    assert re.search(r'Ran 414 tests',results) and re.search(r'^OK$',results,re.M)
    assert pg['closed']==pg['symbols']==pg['ATR_snapshots']==15
    assert not (OUT/'pg_test_data/postmaster.pid').exists(),'Test server must be stopped before completion'
    rows=''.join('<tr><td>'+html.escape(s)+'</td><td>'+format(r['reference_atr_bps'],'.12f')+'</td><td>'+str(r['original']['false_breakout_point_1_offset_bps'])+'</td><td>'+str(r['original']['false_breakout_point_2_distance_bps'])+'</td><td>'+str(r['original']['false_breakout_take_profit_bps'])+'</td><td>'+str(r['original']['false_breakout_stop_loss_bps'])+'</td></tr>' for s,r in config['pairs'].items())
    modules=[('script/atr_geometry.py','ATR14/RMA, validation, immutable geometry, frozen JSON, recovery from NUMERIC(18,8) rounding.'),('script/false_breakout_atr_reference.json','Versioned15 approved day medians and10 original active geometric settings per pair.'),('script/historical_levels.py','Same ATR for cluster width, touch/reset and phase confirmation; snapshot ID on levels.'),('script/market_data.py','Same geometry on all3 real feed/Scanner paths and WallTracker diagnostics; bar-aligned refresh and fail-closed invalid ATR.'),('script/engine.py','Mandatory ATR for new False Breakout admissions, coherent cached snapshots, frozen tick for plans.'),('script/strategies.py','Freeze ATR/scale/parameters/version/tick at creation, preserve1→2→1 and old active scenarios.'),('script/trade_manager.py','Verify frozen levels at creation/Entry; exact PENDING bps restore from JSON; no PnL/fees change.'),('tests/test_atr_geometry.py','17 tests with all15 pairs, market/SQL lifecycle, restart, coarse ticks, real local PostgreSQL.'),('tests/level_snapshot_engine_fixture.py + tests/test_historical_strategies.py','Legacy fixed-bps fixtures now explicitly restore pre-ATR OBSERVING rather than admitting new unapproved ETH scenarios.')]
    body='''<!doctype html><html lang="ru"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>Полная ATR-адаптация False Breakout</title><style>body{font:16px/1.6 Arial;color:#19283b;background:#f3f5f8;margin:0}main{max-width:1180px;margin:auto;padding:28px}section{background:white;border:1px solid #dfe4ec;border-radius:8px;padding:24px;margin:20px 0}h1{font-size:30px}h2{font-size:23px}table{border-collapse:collapse;width:100%;font-size:14px}td,th{padding:9px 12px;border-bottom:1px solid #e0e5eb;text-align:left;vertical-align:top}th{background:#263c56;color:white}pre{white-space:pre-wrap;background:#eef2f8;padding:16px}a{color:#16549e}.scroll{overflow:auto}li{margin:8px 0}</style><main><h1>Полная ATR-адаптация False Breakout: локальная реализация</h1>
    <section><h2>Результат</h2><p>Реализована только модель B: scale=ATR14_bps/reference_ATR_bps, без ограничения0.5–2. Все10 активных ценовых параметров масштабируются вместе, из утверждённых настроек30.11.2026МСК. Рабочие данные, настройки и VPS не изменялись; deployment/restart production не выполнялись.</p><p><b>414 тестов успешно,0 пропущено</b>, включая настоящую изолированную PostgreSQL18.4. Проверены15 разных пар:15 сохранённых CLOSED с ATR-снимками, восстановлением PENDING и сменой текущего ATR после restart. Тестовый кластерlocalhost:65439 остановлен после проверок.</p></section>
    <section><h2>Модули</h2><div class="scroll"><table><tr><th>Файл</th><th>Изменение</th></tr>'''
    body+=''.join('<tr><td>'+html.escape(p)+'</td><td>'+html.escape(d)+'</td></tr>' for p,d in modules)
    body+='''</table></div></section><section><h2>Адаптивные расстояния</h2><p>Scanner distance, P1 offset, P2 from rounded P1, wall↔historical level tolerance, Trendln cluster pctbound, touch zone, touch reset, break confirmation offset, TP и SL. pctbound остаётся долей цены в API;0.002=20bps. Все остальные thresholds проверены: share_bps — вероятности, legacy entry/stop/bounce/breakout-поля — другие стратегии или неиспользуемые fallback, их перенос в ATR не выполнен. V2/V3 не включались.</p><p>Не изменены40s STABLE,600s P1→Entry,900s PENDING, observation timeout, число подтверждающих свечей, Wall Ratio, абсолютный notional стены, ставка30, плечо25, комиссии, список пар и OPEN-лимиты. База PairSettings остаётся исходной; эффективная геометрия — неизменяемая overlay в памяти, не SQL UPDATE настроек.</p></section>
    <section><h2>Эталонные значения</h2><p>ATR14/RMA на закрытых5m свечах дня30.11МСК. Период UTC:[29.11 21:00;30.11 21:00). Значения дословно сверены с завершённым исследованием; новый fit отсутствует. Все10 исходных порогов каждой пары — в versioned JSON.</p><div class="scroll"><table><tr><th>Пара</th><th>Reference ATR bps</th><th>P1 bps</th><th>P2 bps</th><th>TP bps</th><th>SL bps</th></tr>'''+rows+'''</table></div><p>Версия: <code>FB_ATR_B_20261130_MSK_V1</code>. Код поставки должен включать JSON-файл рядом с atr_geometry.py.</p></section>
    <section><h2>Согласованность и время</h2><p>Один закрытый candle snapshot используется для ATR и исторических уровней. Проверяются warmup≥250 свечей, непрерывная5m сетка, OHLC, конечность/положительность и отсутствие будущих свечей. У каждой цены уровня и результата Scanner есть snapshot ID; новый сценарий запрещён при несовпадении поколений. ЕгоATR, candle_end, reference, scale, original/applied parameters, config version/hash иtick сохраняются один раз.</p><p>Новые сценарии требуют последнюю закрытую свечу; при её недоступности нет скрытого перехода к fixed bps. Фоновое обновление синхронизировано с границами5m; восстановление после ошибки с ограниченным повтором через5s, без частых SQL-записей. Кэш immutable overlays ограничен256 элементами. P1/2 и TP/SL-bps не пересчитываются в ожидании или PENDING; TP/SL цены по прежним anchors считаются от фактического fill.</p></section>
    <section><h2>Сохранение и обнаруженный нюанс PostgreSQL</h2><p>Данные хранятся в уже существующем <code>strategy_metadata.scenario.atr_geometry</code> и копии <code>strategy_metadata.atr_geometry</code>; состояние сценария — в имеющемся strategy_state. Новых колонок, таблиц, VIEW и миграций нет. Старые NULL не заполняются, история не пересчитывается.</p><p>Настоящая PostgreSQL выявила округление TP/SL-bps в NUMERIC(18,8). При restart это могло вызывать PENDING_UPDATED и повторное disarm. Точные значения теперь восстанавливаются из frozen JSON только у PENDING и только в пределах погрешности SQL-округления≤5.01e−9. ATR заново не рассчитывается. Подозрительное отличие блокирует вход, а не угадывается. OPEN exits и CLOSED не переписываются.</p><p>Обычные lifecycle updates сохраняют metadata; защита перед Entry проверяет checksum/согласованность frozen values. Не создаётся отдельная таблица массовых отмен.</p><pre>SELECT id, symbol, status, take_profit_bps, stop_loss_bps,
 strategy_metadata->'scenario'->'atr_geometry' AS atr_geometry,
 strategy_metadata->'scenario'->'atr_geometry'->'applied_parameters'
   ->>'false_breakout_take_profit_bps' AS exact_tp_bps,
 strategy_metadata->'scenario'->'atr_geometry'->'applied_parameters'
   ->>'false_breakout_stop_loss_bps' AS exact_sl_bps
FROM public.virtual_trades ORDER BY id DESC LIMIT20;</pre></section>
    <section><h2>Проверки</h2><ul><li>Все15 пар: ×0.5/×1/×2/×4, пропорции доtick; ×4 подтверждает отсутствие C-clipping.</li><li>Все15 пар: одинаковый scale в Scanner/WallTracker и переданных в Trendln/touch/phase параметрах. Граница wall↔level проверена отдельно.</li><li>30 long/short сценариев через обычный Engine:OBSERVING→P1→P2→PENDING→OPEN→CLOSED, смена ATR не меняет frozen geometry.</li><li>Рестарт OBSERVING и PENDING; сериализацияJSON,8-decimal precision regression; invalid/future/stale/gapped candles.</li><li>ADA с coarse tick на обеих сторонах; точные anchors, порядокP1/P2 иTP/SL.</li><li>Изолированная SQLite и настоящий PostgreSQL18.4; фактическое повторное чтениеJSON/колонок всех15 пар послеrestart/open/close.</li><li>Существующие600s race/deadline/rollback тесты, бухгалтерия и остальные тесты сохранены. Старые ETH fixtures теперь явно обозначают восстановленные pre-ATR сценарии; ATR-гейт в Engine не отключён.</li><li>changes.patch применён к отдельным копиям исходногоcommit; полученные файлы совпали с рабочими. Drain-patch проверен отдельно: нет новых admissions, существующийATR PENDING открывается и штатно закрывается.</li></ul></section>
    <section><h2>Совместимость и оставшиеся риски</h2><ul><li>Предыдущие PENDING/OPEN продолжаются без перевода в ATR. Legacy OBSERVING сохраняет старыеP1/P2; отсутствующий ATR не выдумывается. Неизвестные ранее TP/SL не восстанавливаются из будущих свечей.</li><li>Неизвестный symbol без утверждённого reference, timeframe≠5m, недостаточный warmup и недостоверный ATR блокируют новые admissions.</li><li>При задержке следующей закрытой свечи Scanner не допускает новые стены. Непрерывная квалификация стены после перерыва может потребовать заново40s; порогSTABLE и логика WallTracker не изменены.</li><li>Нет risk cap и C-clipping: большой ATR увеличивает SL и денежный риск при прежнем notional. В доменно недопустимых значениях≥10000bps/cluster fraction≥1 новый сценарий отклоняется, а не ограничивается до другого scale.</li><li>Tick округление может существенно менять реальные пропорции. TP может стать малым относительно комиссии; новый fee/risk filter намеренно не добавлен.</li><li>Исторические level clusters иACTIVE/BROKEN могут меняться при новом scale; алгоритм фаз сохранён, но входной порог адаптивен. Уже созданный сценарий не переоценивается по новому уровню.</li><li>Старые поля геометрии в Telegram/БД показывают сохранённые базовые bps. Их изменение не заменяет утверждённыйreference JSON моделиB. Фактически применённые значения доступны в metadata/диагностике; новые команды/разделы не добавлены.</li><li>PostgreSQL тестировалась на18.4; production16.15 не затрагивалась. Новый код не использует новых SQL-функций или миграций. Историческая прибыльность и production latency этим тестом не доказываются.</li></ul></section>
    <section><h2>Откат и применение</h2><p>Исходныйcommit <code>1b6ba9a05f9b7111495b451e369cd04147e8421c</code> сохранён в baseline.json; baseline_code.zip — git archive сCRC/SHA. changes.patch — проверенный полный diff включая новыефайлы. Сейчас никакого deployment нет.</p><p><b>Простой запуск старого кода при активных ATR-сценариях небезопасен:</b> он игнорирует frozen ATR TP/SL и способен перепланировать PENDING в fixed bps. После отдельного решения по rollback: сохранить актуальную резервную копию/состояние; применить проверенный drain_before_rollback.patch к этой версии (по отдельному разрешению на deployment/restart), дождаться штатного завершения всех OBSERVING/PENDING/OPEN и лишь затем вернуть старый код. Drain отключает только новые допуски; не очищаетDB и не отменяет существующие планы. Патч сейчас не применён.</p><p>Не использовать ENTRIES_PAUSED как безусловный drain: существующая реализация отменяет PENDING. Не восстанавливать старую копиюDB поверх новых сделок. Rollback только кода/новыхфайлов после отсутствия активных ATR; CLOSED JSON остаётся в БД. Подробный порядок — ROLLBACK.txt.</p><p>Для будущей установки нужны все7 runtime-файлов целиком, совместимые зависимости исходного проекта и отдельное разрешение пользователя. Миграция не нужна. До старта проверить доставкуreferenceJSON и поведение в отдельной среде. Не совмещать установку со сбросом истории или баланса.</p></section></main></html>'''
    body=body.replace('LIMIT20','LIMIT 20')
    (OUT/'report.html').write_text(body,encoding='utf-8')
    rollback='''Безопасный откат ATR B. Сейчас ничего не применяется.
Исходный commit:1b6ba9a05f9b7111495b451e369cd04147e8421c.
baseline_code.zip — точный git archive исходного HEAD, CRC/SHA в baseline.json.
Он содержит также ранее tracked research; не является резервной копией PostgreSQL.

До deployment: достаточно сохранить текущий diff/новые файлы и выборочно вернуть
только изменённые runtime/test файлы из исходногоcommit. Не использовать git clean
или reset --hard: в workspace есть предшествующие пользовательские research-файлы.
Не распаковывать весь baseline поверх проекта без проверки списка файлов.

После deployment с активнымиATR-сценариями старый код запускать сразу нельзя.
1. По отдельному разрешению сохранить текущую БД/стратегическое состояние и код.
2. На этой версии проверить git apply --check drain_before_rollback.patch.
   Затем отдельно согласовать его установку/restart. Сейчас патч НЕ применён.
3. Drain остаётся на моделиB для существующих сигналов, но не допускает новых.
   Не включаетA/C, не очищаеттаблицы, не отменяетPENDING, не закрываетOPEN вручную.
4. Дождаться штатного завершения активныхATR OBSERVING/POINT1/POINT2/PENDING/OPEN.
   Контроль: virtual_trades.status и strategy_state по всем15 парам. CLOSED не активны.
   ENTRIES_PAUSED для этого не подходит: старый runtime отменяетPENDING.
   ОжиданиеOPEN может быть долгим; принудительные действия требуют решения пользователя.
5. Только при нулевом числе активныхATR сценариев/сделок вернуть указанныйcommit
   и исходные runtime-файлы. Удалять только два новых runtime-файла ATR можно после
   проверки, что старыйкод их не импортирует; research/тестовую историю не удалять.
6. БД не восстанавливать из устаревшей копии: иначе будут потеряны новые сделки.
   Схема не менялась, новыеCLOSED metadata совместимы со старымчтениемJSON.

Патчdrain локально проверен на копии стратегии: новые сценарии блокируются,
существующийATR PENDING→OPEN→CLOSED сохраняет параметры, новыхcancelled строк нет.
Файлыchanges.patch/drainpatch не должны применяться автоматически скриптом deployment.
'''
    (OUT/'ROLLBACK.txt').write_text(rollback,encoding='utf-8')
    (OUT/'README.txt').write_text('''Локальная реализация ATR B,07.12.2026.
Начните с report.html. Все414 тестов пройдены, включая настоящую PostgreSQL.
Полный лог:full_postgres_suite.txt. postgres_receipt.json подтверждает15 пар,
15 CLOSED и15ATR snapshots в atr_geometry_test localhost:65439.
Тестовый кластер вpg_test_data остановлен, рабочаяcryptobase не использовалась.
Никакихproduction deployment/restart/SQL изменений не было.

changes.patch — все изменения и новыефайлы. Патч проверен forwardapply к baseline.
baseline_code.zip — исходныйgit archive (~398MB), SHA/CRC вbaseline.json.
drain_before_rollback.patch — НЕ применён, исключительно будущий безопасный drain
после отдельногоразрешения. ROLLBACK.txt описываетусловияотката.
Версию B нельзя просто заменитьстарымкодом, покаестьактивныеATR сценарии.
reference_verification.json подтверждаетсовпадение всех15 R и исходныхнастроек
с утверждённымисследованием30.11.2026МСК. Ничего не подбиралось заново.

Применение новойверсии наVPS требует отдельногоразрешения. Миграции не требуется.
ФактическиеATR/scale/полнаягеометрия вstrategy_metadata.scenario.atr_geometry.
ТочныеTP/SL-bps надо читатьизJSON:Numeric(18,8) колонки округляютпроекцию.
ИзменениястарыхгеометрическихполейадминкинепереопределяютversionedreferenceJSON.

Проверки локально: PYTHONPATH=кореньпроекта; DATABASE_URL указываетТОЛЬКО на
изолированную*_test БД localhost:65439; ATR_TEST_DATABASE_URL и
LEVEL_SNAPSHOT_TEST_DATABASE_URL равныему; RUN_POSTGRES_INTEGRATION=1;
python -m unittest discover -s tests
Вне PostgreSQL opt-in тесты пропускаются. Не устанавливатьэтипеременные наproduction.
Подготовленныйтестовыйкластер не запущенавтоматическипри импорте/старте приложения.
В коде тестов и в PostgreSQL остаются лишь синтетические рыночные данные.
''',encoding='utf-8')
    save={'tests':414,'passed':414,'skipped':0,'postgres':pg,'postgres_test_cluster_stopped':True,
          'patch_forward_verified':True,'approved_reference_verified':True,'production_changed':False,
          'drain_patch_applied':False,'files':patch['files']}
    (OUT/'completion_receipt.json').write_text(json.dumps(save,ensure_ascii=False,indent=2),encoding='utf-8')
    # Compact delivery: code, patch and evidence, not the large baseline/PG cluster.
    deliver=['report.html','README.txt','ROLLBACK.txt','changes.patch','drain_before_rollback.patch',
             'baseline.json','patch_verification.json','reference_verification.json','drain_verification.json',
             'postgres_receipt.json','completion_receipt.json','full_postgres_suite.txt']
    dest=OUT/'atr_implementation_review.zip'
    with zipfile.ZipFile(dest,'w',zipfile.ZIP_DEFLATED) as z:
        for p in deliver:z.write(OUT/p,p)
        for p in patch['files']:z.write(ROOT/p,'code/'+p)
    with zipfile.ZipFile(dest) as z:assert z.testzip() is None
    (OUT/'bundle_receipt.json').write_text(json.dumps({'bytes':dest.stat().st_size,'sha256':hashlib.sha256(dest.read_bytes()).hexdigest(),'CRC':'PASS'}))
    print('Local implementation report, rollback instructions and compact review bundle saved')
if __name__=='__main__':main()

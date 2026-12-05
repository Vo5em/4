НЕЗАВИСИМЫЙ АУДИТ. 03.12.2026. СРЕЗ 11:34:59 UTC.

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

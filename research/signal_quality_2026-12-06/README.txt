Материалы исследования False Breakout, 06.12.2026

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

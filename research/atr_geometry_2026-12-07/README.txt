Исследование полной ATR-геометрии False Breakout, 07.12.2026

Начните с report.html. conversion.html — все180 пересчётов (10 активных
и2 dormant геометрических поля ×15 пар) и локальный калькулятор.
shadow_plan.html — проект будущего независимого виртуального теста.
HTML и изображения работают без сервера и доступа к сети; оставьте структуру
каталога. Калькулятор ничего не записывает в бот/биржу/PostgreSQL.

reference_ATR.csv — дневная/сигнальная/Entry медиана всех15 пар.
reference_candles_ATR.csv —4320 эталонных5m свечей с ATR/TR в цене и bps.
entry_ATR_all_history.csv —1217 исходных Entry, causal ATR и реальные параметры.
parameter_conversion.csv — исходные bps, R, k, текущие эквиваленты A/B/C,
альтернативные signal/UTC знаменатели. Числа до округления tick.
quantization.csv — идеальные/округлённые P1/P2/TP/SL для обеих сторон.
current_risk.csv — сопоставимый риск при750USDT номинала, не прогноз прибыли.
JSON содержит полные распределения и доказательства происхождения.

Источники и дата:
current_snapshot.json — READ ONLY repeatable-read cryptobase от07.12.2026
01:46:12.039720UTC.109 CLOSED в живой БД на этом срезе.
history_union.json —1217 уникальных закрытий из исторических PostgreSQL
снимков/предсбросной копии и старой пользовательской CSV, без конфликтов.
history_sources.json — происхождение/SHA и ограничения охвата.
inputs — неизменённые копии трёх исторических DB snapshots для восстановления
настроек, trade_levels.py для точной Decimal-квантизации и старого CSV.
CSV не содержит strategy_metadata, поэтому scenario timestamp/P1/P2 для
таких строк не выдумывались. Старые records не переписаны.
candles — публичные Bybit linear5m OHLC, непрерывные, только закрытые
до07.12.2026 01:45UTC. Манифест содержит SHA, источник, tickSize/minNotional.
Рабочие market_prices устарели и не подменяют текущие закрытые candles.

Ключевые ограничения:
День+160Net не установлен однозначно. Ближайший —30.11МСК,+139.03852722,
82 CLOSED; UTC,+108.78605255,73 CLOSED. Это условная калибровка единиц,
не подтверждённый искомый эталон и не оптимальная настройка.
R известен лишь после30.11 21:00UTC. Более ранние расчёты ex-post,
не out-of-time backtest. Прибыльный выбор дня сам создаёт selection bias.
Signal median относится только к сохранённым исполненным сценариям.
Поток всех отказов/WallTracker/L2 отсутствует. Финансовая выгода/частота/DD
новых B/C неизвестны. Пересчёт старых Entry не выдан за replay.
Текущая конфигурация A не идентична всей старой истории:600s тогда не было,
а для CSV часть настроек неизвестна. Фактический Net показан раздельно
по reset-эпохам, не искусственной общей кривой баланса.

Воспроизведение локально:
Сохранённые inputs/candles/union достаточны для пересчёта анализов.
Python + numpy,pandas,matplotlib; versions в environment.json.
Из корня исходного проекта:
research/level_audit_2026-11-29/analysis_env/Scripts/python.exe
research/atr_geometry_2026-12-07/analyze.py
Затем тем же Python последовательно quantization.py, report.py, tests.py.
Скрипты используют каталог своего файла. В архиве сохранены fallback inputs
для source_config и Decimal-калькулятора; полная проверка неизменности
production source hashes требует исходного repo, который в архив не включён.
Не запускайте capture.py/fetch_candles.py/inventory.py для воспроизведения
этого frozen среза: они получают другой момент данных или источники.
Не запускайте inputs/*.py как торговое приложение.
geometry.py — изолированный immutable прототип, НЕ integration в бота.
tests.py:11 проверок ATR/causality/accounting/ratio/freeze/restart/ticks/SHA.
check_calculator.cjs:225 numeric cases,15 пар,3 модели, invalid inputs;
Node minimal DOM, не браузерный screenshot-тест.4 scientific figures просмотрены.
Ни deployment, ни миграция, ни restart, ни изменение параметров не выполнялись.

Архив содержит частную историю торговли; не предназначен для публикации.
Полноценной pg_dump backup в нём нет. .env, паролей и SSH-ключей нет.
manifest.json — SHA256 файлов, bundle_receipt.json — размер/SHA ZIP и CRC.

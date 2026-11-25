# Сохранение выбранного уровня False Breakout

> Устаревший вариант с VIEW заменён по уточнению пользователя. Актуальная реализация — пять физических колонок public.virtual_trades; см. ../manual_review_2026-11-25/physical_level_columns.md. SQL-файл создания VIEW удалён из локальной подготовки; представление нигде не применялось в рамках этой работы.

Подготовлено локально. Миграция PostgreSQL и deployment не выполнялись.

## Уже существующий путь данных

При первом сопоставлении STABLE-стены с ближайшим подходящим ACTIVE-уровнем `FalseBreakoutStrategy` копирует в сценарий скалярные значения `level_price`, `level_type`, `level_status`, `level_distance_bps`. При формировании PENDING копия сценария передаётся в `TradeSignal.strategy_metadata.scenario`. `TradeManager` переносит metadata в сделку, репозиторий сохраняет JSON в уже имеющуюся колонку `virtual_trades.strategy_metadata`. Открытие и закрытие сделки этот снимок уровня не пересчитывают.

Поэтому дополнительные колонки с теми же значениями в таблице не создавались. Прежняя CSV-выгрузка не включала `strategy_metadata`; отсутствие полей в CSV не означало отсутствия механизма сохранения в текущем коде. Полнота metadata старых строк в рабочей БД локально не проверялась.

## Изменение

При создании только нового сценария дополнительно копируется `level_detected_at` из `current_phase_calculated_at` выбранного уровня. Адаптер Trendln записывает туда общую `calculated_at` снимка сразу после расчёта уровней. Это время определения уровня в данном снимке, не время его первого появления в истории. Если timestamp недоступен, сохраняется JSON null; время создания сценария или текущее время вместо него не подставляется.

Существующие восстановленные OBSERVING/POINT_1_REACHED/PENDING/OPEN-сценарии не дополняются этим ключом. Обновления Trendln, включая изменение цены, статуса или метки времени источника, не меняют сохранённые факты выбранного уровня.

В ручной миграции `database/migrations/20261124_false_breakout_level_snapshot_view.sql` подготовлено представление `false_breakout_trade_levels`. Оно предоставляет остальные поля сделки и пять SQL-полей с запрошенными именами:

| Поле представления | Существующий источник JSON |
|---|---|
| historical_level_price (numeric) | scenario.level_price |
| historical_level_type (text) | scenario.level_type |
| historical_level_status (text) | scenario.level_status |
| historical_level_detected_at (timestamptz) | scenario.level_detected_at |
| wall_level_distance_bps (numeric) | scenario.level_distance_bps |

Представление не хранит дубликатов, не выполняет UPDATE/backfill и не подменяет отсутствующие значения. Если в старой сделке снимок есть, SQL покажет имеющиеся значения; отсутствующие ключи и отсутствующий JSON дадут SQL NULL. Миграция не подключена к автоматическому запуску приложения. Она требует уже существующую колонку `strategy_metadata`.

Код модели БД и репозитория менять не потребовалось. Ни Trendln, ни ACTIVE/BROKEN, ни Scanner, ни Point 1/Point 2, ни TP/SL, ни условия исполнения, ни Telegram не изменены.

## Проверки

`python -m unittest tests.test_false_breakout_level_snapshot -v`

Полный локальный прогон `python -m unittest discover -v`: 363 теста, 361 прошёл, 2 PostgreSQL-теста пропущены. Результат сохранён в `local_test_results.txt`. `git diff --check` не выявил ошибок пробелов.

Локальные проверки используют настоящие стратегию, TradeManager, функции сохранения репозитория и SQLAlchemy ORM, с фиксацией JSON в изолированной SQLite in-memory и чтением в новой сессии. Проверяются BID/LONG и ASK/SHORT, выбор ближайшего допустимого уровня среди нескольких (включая неверный тип и BROKEN), обновления Trendln, SCENARIO → PENDING → OPEN → CLOSED, сохранение strategy_state, перезапуск, отсутствие времени источника, старые сценарии и NULL metadata старых сделок. Тесты этого файла не записывают lifecycle-события в рабочий журнал.

Дополнительный PostgreSQL-тест представления включается только через `RUN_POSTGRES_INTEGRATION=1` и локальный DATABASE_URL с именем базы, заканчивающимся на `_test`. Он создаёт уникальную тестовую схему внутри транзакции, проверяет миграцию дважды, типы результата, NULL старых строк и отсутствие изменения исходного JSON, затем откатывает всю транзакцию. В рамках этой задачи PostgreSQL-тест не запускался: отдельная одноразовая PostgreSQL не предоставлена. SQLite-проверки не заменяют проверку SQL-представления на PostgreSQL.

## SQL после отдельного разрешения на применение представления

```sql
SELECT id, symbol, side, opened_at, closed_at,
       entry_fill_price, exit_price, profit_usdt,
       wall_price, wall_size, wall_ratio, wall_id,
       historical_level_price, historical_level_type,
       historical_level_status, historical_level_detected_at,
       wall_level_distance_bps
FROM false_breakout_trade_levels
WHERE status = 'closed'
ORDER BY closed_at DESC, id DESC;
```

Для одной сделки можно заменить фильтр на `WHERE id = 12345`.
Для отображения timestamptz с явным UTC используйте `historical_level_detected_at AT TIME ZONE 'UTC'`.

До установки представления тот же снимок доступен обычным SELECT из существующего JSON, без изменения схемы:

```sql
SELECT id, symbol, side, status, wall_price,
       (strategy_metadata #>> '{scenario,level_price}')::numeric
           AS historical_level_price,
       strategy_metadata #>> '{scenario,level_type}' AS historical_level_type,
       strategy_metadata #>> '{scenario,level_status}' AS historical_level_status,
       (strategy_metadata #>> '{scenario,level_detected_at}')::timestamptz
           AS historical_level_detected_at,
       (strategy_metadata #>> '{scenario,level_distance_bps}')::numeric
           AS wall_level_distance_bps
FROM virtual_trades
WHERE strategy_id = 'false_breakout' AND status = 'closed'
ORDER BY closed_at DESC, id DESC;
```

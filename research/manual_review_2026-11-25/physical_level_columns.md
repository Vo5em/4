# Физические колонки уровня False Breakout

Подготовлено локально. Рабочая PostgreSQL и VPS не изменялись, deployment и миграции не выполнялись.

## Схема

В модели `VirtualTrade` (`database/models.py`) добавлены пять nullable колонок без defaults:

| Колонка public.virtual_trades | Тип PostgreSQL |
|---|---|
| historical_level_price | NUMERIC |
| historical_level_type | TEXT |
| historical_level_status | TEXT |
| historical_level_detected_at | TIMESTAMPTZ |
| wall_level_distance_bps | NUMERIC |

Ручная транзакционная миграция: `database/migrations/20261125_virtual_trade_historical_level_columns.sql`. Использует ADD COLUMN IF NOT EXISTS, lock_timeout=3s и statement_timeout=30s. При занятой таблице миграция должна завершиться ошибкой и откатом, после чего её можно повторить в подходящее окно. Старые строки получают NULL; UPDATE/backfill, удалений и defaults нет. Предыдущий локальный файл создания VIEW удалён. Представление не используется и не требуется.

Миграция намеренно не добавлена в автоматический startup. Для существующей БД перед запуском обновлённого кода необходимо отдельно разрешить и применить миграцию: ORM будет ожидать физические колонки. Для новой пустой БД create_all создаст их из модели. Не следует запускать приложение как способ применения этой миграции: старый startup содержит и другие действия, не относящиеся к задаче.

## Источник и перенос

1. При создании нового сценария `FalseBreakoutStrategy` уже фиксирует именно выбранный ACTIVE-уровень в скалярных полях `level_price`, `level_type`, `level_status`, `level_distance_bps`. Сохраняется также `level_detected_at` из существующего `current_phase_calculated_at` снимка Trendln. Эта метка — время расчёта снимка, не время первого появления уровня на графике. Если её нет, остаётся NULL, текущее время вместо неё не используется.
2. Сигнал PENDING содержит копию этого сценария в `strategy_metadata.scenario`.
3. При создании новой сделки `TradeManager` копирует эти пять фактов в одноимённые поля записи сделки. Timestamp переводится из ISO-строки в datetime для TIMESTAMPTZ. Отсутствующий, некорректный или не содержащий часовой пояс timestamp остаётся NULL; цена, тип, статус и расстояние сохраняются независимо от наличия времени.
4. Общий путь `_virtual_trade_values` передаёт новые колонки ORM при INSERT. Все функции записи, которые используют этот путь, получают одинаковое поведение. При UPDATE эти пять полей намеренно исключаются: сохранение OPEN/CLOSED не может изменить снимок или заполнить старую запись из более нового источника.
5. `_trade_dict` читает физические колонки из БД. После перезапуска TradeManager получает уже сохранённые значения; повторный поиск или восстановление уровня по актуальному Trendln не выполняется.

Существующие JSON-метаданные сохраняются. Старые строки, включая PENDING/OPEN с уже имеющимся JSON, не заполняются задним числом. Новая запись получает доступные реальные поля своего сценария уже на стадии PENDING; при открытии они находятся в строке сделки и сохраняются после закрытия. Изменение не модифицирует поиск уровня, ACTIVE/BROKEN, Scanner, Point 1/Point 2, TP/SL, правила входа/выхода или Telegram.

## Проверки

Полный локальный прогон: 364 теста, 362 прошли, 2 PostgreSQL integration tests пропущены. Вывод — `physical_columns_test_results.txt`. `git diff --check` выполнен без ошибок пробелов.

`python -m unittest tests.test_false_breakout_level_snapshot -v`

Проверки используют реальные стратегию, TradeManager, функции записи/чтения репозитория и SQLAlchemy ORM с отдельной SQLite in-memory. Проверяется не только JSON: физические колонки читаются из новой ORM-сессии после commit на PENDING, OPEN и CLOSED, в обоих направлениях. Между шагами обновляется Trendln и восстанавливаются стратегия и менеджер после перезапуска. Дополнительно проверяются запрет перезаписи колонок при UPDATE, отсутствие backfill старого PENDING даже при наличии JSON, NULL при отсутствии времени источника и сохранение старых метаданных.

Подготовлен отдельный PostgreSQL integration test для типов колонок, повторного применения DDL и NULL старых строк. Он допускается только при RUN_POSTGRES_INTEGRATION=1 с localhost и именем базы *_test, выполняется в уникальной тестовой схеме и откатывается целиком. Он не запускался без отдельной тестовой PostgreSQL; SQLite не подтверждает применение миграции на PostgreSQL.

## SQL после разрешённой миграции и deployment

```sql
SELECT
    id,
    symbol,
    side,
    wall_price,
    historical_level_price,
    historical_level_type,
    historical_level_status,
    historical_level_detected_at,
    wall_level_distance_bps
FROM public.virtual_trades
ORDER BY id DESC
LIMIT 20;
```

Этот запрос читает реальные колонки самой таблицы; JSON-операторы и VIEW не нужны.

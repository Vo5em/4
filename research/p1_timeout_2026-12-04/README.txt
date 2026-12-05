False Breakout: дополнительный общий лимит Point 1 → Entry.

Параметр TradingSettings.false_breakout_p1_to_entry_timeout_seconds.
По умолчанию 600 секунд. Переменная окружения:
FALSE_BREAKOUT_P1_TO_ENTRY_TIMEOUT_SECONDS=600
Настройка общая; индивидуальные настройки 15 пар и TTL PENDING=900 не меняются.

Первое P1 — существующее пересечение Point 1 в OBSERVING на подтверждённом
ticker. Используется UTC-время рыночного события, если оно доступно, иначе
UTC-время наблюдения процесса. Будущий timestamp ограничивается текущим now.
В scenario сохраняются неизменные point_1_reached_at, снимок общего лимита
p1_to_entry_timeout_seconds и p1_to_entry_deadline_at. Они передаются в
strategy_metadata.scenario и существующий pair_strategy_configs.strategy_state.
Схема PostgreSQL не меняется, SQL-миграция не требуется.

Условие открытия строго now < deadline. При now >= deadline:
P1_TO_ENTRY_TIMEOUT. Повторное P1, P2, PENDING, обновление стены и рестарт
не выдают новый бюджет. Legacy PENDING без достоверного первого P1 отменяется
с P1_TO_ENTRY_TIME_UNAVAILABLE: время не восстанавливается по created_at.
OPEN/CLOSED, их PnL и исторические уровни не переписываются.

Проверки выполняются при развитии сценария, существующим фоновым сервисом
раз в секунду, перед созданием PENDING и непосредственно перед OPEN под RLock.
Без рыночных событий отмена наблюдается на следующем проходе сервиса (~1 s),
но проверка перед OPEN применяет точную границу 600 s независимо от сервиса.
Сохранение отмены существующего PENDING и состояния сценария атомарно;
при ошибке persistence восстанавливаются оба состояния. Вход при этом всё
равно защищён проверкой абсолютного deadline; ошибка записи не продлевает его.

До PENDING виртуальная сделка при timeout не создаётся: сохраняется лишь
изменение состояния сценария. Повторные sweeps без изменений SQL не вызывают.
Терминальный запрет того же wall_id сохраняется при потере квалификации стены
и после рестарта. Смена статуса ACTIVE/BROKEN после начального допуска не
является новым условием отмены. Подтверждённое физическое REMOVED/CONSUMED
заканчивает lifecycle; новая стена с новым first_seen_at независима.
Если исчезновение произошло во время отключения feed и не наблюдалось,
неизвестную замену стены на той же цене консервативно не считают новым сигналом.
Подтверждённое завершение lifecycle сохраняется в компактном JSON-маркере
ended_wall_lifecycles (последний маркер на сторону/цену), чтобы старая строка
CANCELLED/CLOSED после рестарта не передала свой ID уже новой стене.

Локальные тесты: tests/test_false_breakout_p1_timeout.py.
Включают настоящую запись/чтение JSON через repository на изолированной
SQLite и восстановление данных теми же mapper-функциями, что для PostgreSQL.
К рабочей PostgreSQL тесты не подключаются. Для применения нужны все
изменённые Python-модули вместе; production deployment/restart не выполнялись.

Файлы реализации:
script/settings.py — общий валидируемый параметр, env override.
script/false_breakout_timeout.py — единые UTC deadline / причины отмены.
script/strategies.py — первый P1, все стадии, identity и терминальные запреты.
script/trade_manager.py — проверка создания/входа и сериализация с отменой.
script/engine.py — передача общего лимита, фоновые sweeps, атомарное сохранение
и откат scenario + PENDING, восстановление lifecycle.
script/market_data.py — источник восстановленных IDs теперь учитывает сценарии
до PENDING, а не только virtual_trades.
app/runtime.py — обновление ставки/OPEN-limit сохраняет новый общий параметр.
tests/test_false_breakout_p1_timeout.py — 28 новых тестов.
tests/test_historical_strategies.py — отдельная проверка неизменного TTL=900
с большим тестовым P1-бюджетом, чтобы не смешивать два независимых ограничения.
tests/test_false_breakout_level_snapshot.py — legacy-фикстура снабжена известным
временем P1; запрет подстановки обновлённых исторических уровней сохранён.

Итог локального полного набора: 397 tests, OK, skipped=3; 394 выполнены.
Пропущены opt-in тесты настоящей PostgreSQL. Отдельная PostgreSQL в этой
проверке не использовалась; production БД не читалась и не изменялась.
all_tests.txt содержит полный результат; сообщения simulated DB failures
относятся к намеренным тестам rollback, а не к рабочей БД.
Запуск: python -m unittest discover -s tests -q
При локальном запуске opt-in PostgreSQL integration flags должны оставаться
выключенными, если не подготовлена отдельная localhost *_test база.
В приведённой проверке RUN_POSTGRES_INTEGRATION=0 и
LEVEL_SNAPSHOT_TEST_DATABASE_URL не задан (только внутри процесса тестов).

Изменения app/admin.py / tests/test_admin_scaling.py от предыдущей задачи
сохранены; они не являются частью нового ограничения времени.

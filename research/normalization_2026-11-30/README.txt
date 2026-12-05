Исследование универсальной шкалы False Breakout, 30 ноября 2026.

Начать с report.html. Таблица 155 закрытых сделок: trades.html.
Графики: charts/*.png и charts/*.svg. Полные результаты: *.json.
Свечи Bybit: candles/*.json.gz, целостность: candle_manifest.json.
Исходный снимок PostgreSQL приватный, получен только SELECT в READ ONLY.
Ни один рабочий модуль бота или его настройки не изменён.

Повторение расчётов из сохранённых данных, из корня проекта:
  <research-python> research/normalization_2026-11-30/study.py
  <research-python> research/normalization_2026-11-30/supplement.py
  <research-python> research/normalization_2026-11-30/validate_and_extend.py
  <research-python> research/normalization_2026-11-30/build_report.py

Версии зависимостей: environment.txt. В этой сессии использована отдельная
research/level_audit_2026-11-29/analysis_env, а не окружение рабочего бота.
study.py заново строит кэш features_*.pkl.gz из приложенных свечей.
Параметр --reuse-features допустим только для уже проверенного кэша.
Кэш features и окружение Python не включены в архив.

read_snapshot.py и fetch_history.py отдельно обновляют входные данные;
для повторения приведённых цифр запускать их не требуется.
read_snapshot.py использует существующий локальный helper доступа к БД из
research/deployment_safety_2026-11-25/backup_cryptobase.py; секреты не приложены.

Это не бэктест альтернативной стратегии: нет полного архива L2/WallTracker.
Пороги кандидатов уровней являются исследовательскими, применять их к боту
без отдельного разрешения и проверки новых сигналов нельзя.

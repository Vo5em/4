Строгие исторические уровни False Breakout — исследование 30 ноября 2026.

Начать с report.html. Визуальная проверка: visual_review.html (80 примеров,
15 пар, локальные интерактивные SVG, без внешних CDN).

Граница разрешений: только исследование. Не изменены рабочие Python-модули,
production PostgreSQL, сделки, баланс, настройки или процесс бота.
capture_readonly.py выполняет только SELECT в READ ONLY через SSH.
Секреты доступа в архив не включены. Снимок сделок/настроек приватный.

Повторение из корня существующего проекта, с изолированным research Python:
  python research/strict_levels_2026-11-30/validate.py
  python research/strict_levels_2026-11-30/experiment.py
  python research/strict_levels_2026-11-30/compare.py
  python research/strict_levels_2026-11-30/finalize_metrics.py
  python research/strict_levels_2026-11-30/synchronize_controls.py
  python research/strict_levels_2026-11-30/local_controls.py
  python research/strict_levels_2026-11-30/audit_trades.py
  python research/strict_levels_2026-11-30/additional_metrics.py
  python research/strict_levels_2026-11-30/visual_review.py
  python research/strict_levels_2026-11-30/build_report.py
  node research/strict_levels_2026-11-30/check_visual.cjs

Предыдущие данные переиспользуются без изменения:
  research/normalization_2026-11-30/study.py
  research/normalization_2026-11-30/candles/*_5m.json.gz
  research/level_audit_2026-11-29/trendln_production_source.py
Чистые функции script/level_phase.py нужны только для проверки точности A.
Рабочий run.py/ORM/engine не импортируются и не запускаются.
Среда: research/level_audit_2026-11-29/analysis_env; версии из предыдущего
research/normalization_2026-11-30/environment.txt (плюс findiff).

Важные трактовки:
- Общие данные: 120 дней; сравнительные новые решения после прогрева 28d,
  то есть 92d. Последние два 30d-блока — walk-forward, но уже просмотренная
  ранее история, не новый независимый holdout.
- A replay идеализирует свежий Close и нулевую tick-зону; это не полный
  исторический replay ticker/стакана и не торговый бэктест.
- A/B cluster-ID и C/D pivot-ID — разные единицы учёта.
- comparison.json matched controls ретроспективно переносят distance на
  прошлые даты; local_controls.json — полностью причинные same-time placebo.
- Снижение stress break не доказало преимущество реакции над контролем.
- C рекомендуема как аудируемый эталон, а не готовое рыночное улучшение.
- BROKEN reference для A не заменяет нативный восстанавливаемый статус A.

Файлы *_log.txt — логи исследовательских расчётов, JSON/GZ — полные результаты,
charts/ — PNG и SVG; итоговый manifest содержит SHA256 исследовательских файлов.

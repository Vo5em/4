from pathlib import Path
import json,re,html,hashlib

ROOT=Path(__file__).resolve().parents[2];OUT=Path(__file__).resolve().parent
m=json.loads((OUT/'backup_manifest.json').read_text(encoding='utf-8'))
v=json.loads((OUT/'coefficient_verification.json').read_text(encoding='utf-8'))
esc=html.escape
def link(path,label=None):return f'<a href="{esc(path)}">{esc(label or path)}</a>'
def location(path,needle):
    lines=(ROOT/path).read_text(encoding='utf-8').splitlines()
    return next(i+1 for i,line in enumerate(lines) if needle in line)
changes=[
 ('script/false_breakout_exit_experiments.json','FB_ATR_NET72_20261212_V1','Версионированные коэффициенты всех 15 пар, комиссия подбора 7,2 bps, SHA исходного CSV.'),
 ('script/exit_experiment.py','def freeze_exit_policy','Фиксация ATR, коэффициентов, geometry_id, config SHA и контрольной суммы в момент создания сценария. Восстановление не зависит от новой конфигурации.'),
 ('script/settings.py','false_breakout_exit_experiment_id','Общий идентификатор через FALSE_BREAKOUT_EXIT_EXPERIMENT_ID; по умолчанию выключено. Неизвестный ID отклоняется при загрузке настроек.'),
 ('script/engine.py','false_breakout_exit_experiment_id=self','Передача выбранного ID в оба реальных пути планировщика.'),
 ('script/strategies.py','policy = freeze_exit_policy','Фиксация политики только для новых сценариев; PENDING получает сохранённую политику и ID в существующем JSON.'),
 ('script/trade_levels.py','def calculate_levels_from_distances','Абсолютные расстояния Decimal и прежнее округление наружу до tick.'),
 ('script/atr_geometry.py','def _saved_exit_policy','Валидация происхождения и восстановление точных bps из JSON после SQL NUMERIC(18,8); legacy остаётся прежним.'),
 ('script/trade_manager.py','policy = ((trade.get','TP/SL от фактического fill, прежние комиссии и PnL. Отдельная статистика закрытых сделок эксперимента; кошелёк и лимиты общие.'),
 ('app/runtime.py','false_breakout_exit_experiment_id=self','Админские изменения ставки/лимита не теряют ID эксперимента.'),
 ('app/admin.py','def _experiment_scope_label','Подпись области статистики в существующих экранах, без новых команд.'),
 ('tests/test_exit_experiment.py','class ExitExperimentTests','10 новых тестов; 90 комбинаций пара/направление/scale и полный путь 15 пар через реальную PostgreSQL.')]
rows=''.join(f'<tr><td>{p["symbol"]}</td><td>{p["tp_ATR"]}</td><td>{p["sl_ATR"]}</td><td>{"Индивидуальный подбор" if p["individual"] else "Общий fallback"}</td></tr>' for p in v['pairs'])
files=''.join(f'<tr><td>{link("../../"+p,p)}:{location(p,n)}</td><td>{esc(d)}</td></tr>' for p,n,d in changes)
tests=(OUT/'full_tests.log').read_text(encoding='utf-8',errors='replace')
result=re.search(r'Ran (\d+) tests in ([\d.]+)s\s+OK',tests)
assert result
backup_path=Path(m['local_path']).relative_to(ROOT).as_posix()
page=f'''<!doctype html><html lang="ru"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>Новый виртуальный эксперимент ATR TP/SL · 12.12.2026</title>
<style>body{{font:16px/1.6 system-ui,sans-serif;color:#203044;background:#f3f6fa;margin:0}}main{{max-width:1120px;margin:32px auto;background:white;padding:36px;border-radius:16px}}h1{{line-height:1.2}}h2{{margin-top:32px}}table{{border-collapse:collapse;width:100%;margin:16px 0}}td,th{{border-bottom:1px solid #dce4ef;padding:9px 12px;text-align:left;vertical-align:top}}th{{background:#edf3fa}}code,pre{{background:#edf3fa;border-radius:5px;padding:3px 6px;overflow-wrap:anywhere}}pre{{padding:16px;white-space:pre-wrap}}a{{color:#165fb5}}.note{{border-left:4px solid #2976b9;padding:12px 18px;background:#edf5fd}}.grid{{display:flex;gap:14px;flex-wrap:wrap}}.card{{background:#edf7f3;padding:16px;border-radius:10px;flex:1;min-width:170px}}small{{color:#607080}}</style>
<main><small>Подготовлено локально · 12 декабря 2026 · эксперимент выключен по умолчанию</small>
<h1>Индивидуальные ATR TP/SL<br>FB_ATR_NET72_20261212_V1</h1>
<p>Все коэффициенты предварительно сверены с CSV и результатами исследования при 7,2 bps; расхождений нет. Изменения реализованы и протестированы локально. VPS, production PostgreSQL, баланс и работающий бот не изменялись. Deployment, миграция и restart не выполнялись.</p>
<div class="grid"><div class="card"><b>{result[1]} теста</b><br>полный прогон OK, {result[2]} с</div><div class="card"><b>15 пар</b><br>реальная PostgreSQL, полный цикл</div><div class="card"><b>65 сделок сохранены</b><br>копия восстановлена и сверена</div></div>
<h2>Коэффициенты нового эксперимента</h2><table><thead><tr><th>Пара</th><th>TP, ATR</th><th>SL, ATR</th><th>Источник</th></tr></thead><tbody>{rows}</tbody></table>
<p>Источник: {link('../atr_fee_net_2026-12-12/pair_configuration.csv','pair_configuration.csv')}, только строки fit_fee_bps = 7.2; дополнительно сверены results.json. Для fallback нет достаточного индивидуального обоснования: это исследовательский общий коэффициент. Подбор на исторической выборке не является подтверждением будущей прибыльности.</p>
<p>CSV SHA256: <code>{v['csv_sha256']}</code>. {link('coefficient_verification.json','Протокол сверки')}.</p>
<h2>Формулы и фиксация</h2><pre>TP_distance = Decimal(k_tp) × Decimal(frozen_ATR_price)
SL_distance = Decimal(k_sl) × Decimal(frozen_ATR_price)
LONG:  TP = ceil_tick(actual_Entry + TP_distance)
       SL = floor_tick(actual_Entry − SL_distance)
SHORT: TP = floor_tick(actual_Entry − TP_distance)
       SL = ceil_tick(actual_Entry + SL_distance)</pre>
<p>При SCENARIO фиксируются коэффициенты, ATR в цене, geometry_id, experiment_id и SHA конфигурации в <code>strategy_metadata.scenario.exit_policy</code>. PENDING получает уровни относительно Point 1; при OPEN они рассчитываются от фактического fill с теми же абсолютными расстояниями и тем же зафиксированным tick. bps в записи сделки — проекция расстояний на соответствующую цену Entry, а не источник новых расстояний.</p>
<p>Остальные восемь параметров геометрии, ATR/RMA14, Scanner, WallTracker, уровни ACTIVE, Point 1/2, STABLE40, P1→Entry600 и PENDING900 не менялись. Исходный ATRGeometry сохраняется полностью; новая политика выходов хранится отдельно. Рестарт и изменение ATR/выбранного эксперимента не переопределяют уже сохранённые сценарии.</p>
<h2>Комиссии и риск</h2><p>Действующий Maker/Maker сохранён: ставка 0,00036 на входе и на выходе (номинально 7,2 bps за круг). Комиссия входа = N×0,00036, выхода = N×Exit/Entry×0,00036. Поэтому денежная сумма двух комиссий немного зависит от цены выхода. Расчёт PnL и комиссия в script/commission.py не изменены; модель 4 bps не добавлялась.</p>
<p>Из production-снимка: ставка 30 USDT, плечо 25, номинал 750 USDT, глобальный OPEN15, один OPEN на пару, Maker 0,00036 у всех 15 пар. Эти значения не изменены.</p>
<ul><li>BTC: SL = 0,15 ATR. При ATR=20 и Entry=47000 расстояние SL=3 USDT цены; tick0,1 даёт LONG SL46997,0. Узкий стоп не означает малые расходы относительно движения.</li>
<li>OP: SL = 0,135 ATR точно, без округления коэффициента до 0,13/0,14. При ATR=0,0004, Entry=0,06, tick0,00001 сырой SL=0,000054, после округления наружу расстояние=0,00006.</li>
<li>До учёта tick и движения цены грубый порог покрытия 7,2 bps для TP BTC≈2,88 ATR-bps, OP≈20 ATR-bps. При меньшем ATR даже достижение узкого TP может дать отрицательный Net. Новые фильтры по этой причине не добавлены.</li>
<li>Денежный риск не нормализован: N остаётся 750. При ATR/Entry=0,003 и SL4ATR плановый gross-риск≈9 USDT плюс около0,54 комиссий, tick и возможный перескок стопа. При росте ATR риск растёт пропорционально. Широкий SL не ограничивает убыток фиксированной денежной величиной; действующая логика ликвидации/исполнения не изменена.</li></ul>
<h2>История и статистика</h2><p>Физические записи не удаляются, не переписываются и не получают задним числом experiment_id. Схема БД не меняется: достаточно существующего JSON. Активный ID задаётся общим параметром окружения, а ID конкретной сделки берётся из её замороженного сценария.</p>
<p>При включённом ID показатели закрытого Net PnL, wins/losses, WR, недельной статистики и статистики пары выбирают только этот ID. Они начинаются с нуля. Баланс, equity, плавающий P/L, резерв маржи и OPEN/PENDING остаются фактическими общими показателями счёта; старые позиции продолжают занимать лимиты. Доходность эксперимента = закрытый Net / исходный баланс1000. Добавлена явная подпись области статистики в существующих экранах.</p>
<p class="note">Проверено на настоящей восстановленной истории: 65 старых CLOSED сохранены; новый эксперимент: 0 CLOSED, Net0. Баланс остаётся <b>957,3682282 USDT</b>, исходный баланс1000. Сброс баланса не выполняется и не требуется для отдельной статистики.</p>
<p>{link('experiment_queries.sql','Готовые SELECT для pgAdmin')} · {link('restored_experiment_proof.json','Проверка нулевой выборки на восстановленных данных')}.</p>
<h2>Снимок production и резервная копия</h2><p>Согласованный read-only снимок: <b>{m['identity']['snapshot_at']} UTC</b> (03:04:17 МСК). Вся БД выгружена через pg_dump custom с экспортированным snapshot; файл записывался непосредственно локально через SSH, без записи файлов на VPS. Включены все сделки, доступные в БД на этот момент; фильтра по первоначальному исследовательскому снимку нет.</p>
<table><tr><th>Показатель</th><th>Значение</th></tr><tr><td>virtual_trades</td><td>65 CLOSED; 0 OPEN; 0 PENDING; max(id)=76358</td></tr><tr><td>Сохранённые сценарии</td><td>189 OBSERVING, 2 POINT_1_REACHED, 299 CANCELLED</td></tr><tr><td>Процесс бота</td><td>active, MainPID287697; не останавливался</td></tr><tr><td>Настройки</td><td>15 trading_pairs + 15 pair_strategy_configs</td></tr><tr><td>Файл</td><td>{link('../../'+backup_path, m['local_path'])}</td></tr><tr><td>Размер</td><td>{m['bytes']:,} байт</td></tr><tr><td>SHA256</td><td><code>{m['sha256']}</code></td></tr></table>
<p>pg_dump exit0; SHA локального файла совпал с потоком на источнике; pg_restore --list exit0; полное декодирование архива exit0. Затем восстановление exit0 только в <code>{m['restore_database']}</code>. Все 7 таблиц сверены по количеству и полному содержимому: сделки65, блокировки0, пары15, стратегии15, runtime1, цены15, события19. Для шести таблиц совпал исходный последовательный SHA всех колонок; для strategy_change_events различался порядок сортировки Windows/Linux, полное мультимножество строк совпало после независимой канонизации. Никакая строка не пропала и не была заменена.</p>
<p>{link('restore_verification.json','Результаты сверки всех таблиц')} · {link('backup_manifest.json','Полный manifest с настройками и состоянием')}.</p>
<p>Это состояние на момент снимка, а не гарантия отсутствия OPEN/PENDING к будущему переключению. 191 уже начатый сценарий останется со старой политикой и без нового ID, даже если его сделка откроется после переключения; это сохраняет корректность сравнения.</p>
<h2>Тесты и изменения</h2><p>{result[1]} теста — OK, реальная PostgreSQL включена. Новые проверки: все15 пар × оба направления × scale0,5/1,856…/4; дробные коэффициенты; точная граница tick; отклонение fill от P1; freeze на OBSERVING до PENDING; смена конфигурации и ATR; рестарт на PENDING и OPEN; повреждение JSON; широкие SL и обе комиссии; legacy; статистика с общей экспозицией. PostgreSQL-тест проходит SCENARIO→PENDING→restart→OPEN→restart→CLOSED для всех15 пар и проверяет защиту JSON от частичного сохранения NULL. Полный suite включает прежние проверки таймеров, уровней, Scanner/WallTracker и лимитов.</p>
<p>{link('full_tests.log','Полный журнал')} · {link('../../tests/test_exit_experiment.py','Новые тесты')}.</p><table><tr><th>Файл:строка</th><th>Изменение</th></tr>{files}</table>
<h2>Порядок переключения — только после отдельного разрешения</h2><ol>
<li>Повторно проверить read-only фактическую версию VPS, параметры всех15 пар, комиссии и OPEN/PENDING/сценарии. Сохранить настройки, контрольные суммы файлов и количество/ID сделок. Проверить отсутствие другого экземпляра бота.</li>
<li>Штатно остановить записывающие процессы после разрешения. Сделать финальный согласованный pg_dump после остановки, включая новые сделки после сегодняшнего снимка; проверить SHA, TOC и декодирование. Скопировать прежний код и окружение в отдельное место.</li>
<li>Установить совместимый комплект изменённых Python-файлов и оба JSON-файла конфигурации ATR/экспериментов; не выполнять SQL-миграции, сброс, UPDATE старых сделок, очистку strategy_state или восстановление резервной копии. Не менять настройки пар, баланс и лимиты.</li>
<li>В выбранном источнике окружения задать <code>FALSE_BREAKOUT_EXIT_EXPERIMENT_ID=FB_ATR_NET72_20261212_V1</code>. Проверить, что приложение прочитало этот ID и не осталось переопределения из другого EnvironmentFile. Не менять остальные переменные.</li>
<li>До запуска сверить неизменность всех записей и настроек с финальным снимком. Сохранённые OBSERVING/P1/PENDING/OPEN восстановить как есть. Запустить один экземпляр после разрешения; убедиться в нужном statistics_experiment_id и нулевой новой выборке.</li>
<li>На первом действительно новом сценарии проверить exit_policy и ID; на его PENDING и OPEN — коэффициенты, тот же ATR/geometry_id, уровни от фактического fill, tick и Maker0,00036. После CLOSED — обе комиссии и Net PnL. Отдельно проверить, что старые сценарии/сделки сохраняют прежние уровни и не попали в новую выборку.</li>
<li>Для любой последующей версии коэффициентов использовать новый experiment_id; не переиспользовать этот ID для другой конфигурации.</li></ol>
<h2>Откат без потери истории</h2><p>Предпочтительно отключить выбранный ID в окружении, оставив совместимый код. Новые сценарии получат прежнюю базовую политику; уже созданные экспериментальные сценарии сохранят свои выходы, старые и новые записи останутся в БД. Для просмотра завершённого эксперимента остаются SELECT по его ID.</p>
<p>Простой возврат на код до этой реализации небезопасен при наличии экспериментальных OBSERVING/P1/PENDING: прежний валидатор не знает новых TP/SL и может отклонить PENDING. Сначала дождаться естественного завершения всех таких сценариев/сделок либо оставить совместимый обработчик frozen exit_policy; отмена требует отдельного решения. Полная реставрация старой БД не используется как обычный откат, поскольку уничтожила бы более новые записи. При инциденте сначала остановить запись, сохранить новый снимок и журнал, затем разбирать конкретную ошибку.</p>
<p class="note"><b>Сейчас переключение не применено.</b> Production не изменён. Локально подготовлены код, тесты, проверенная копия и инструкции; рабочий бот не останавливался и не перезапускался.</p></main></html>'''
(OUT/'report.html').write_text(page,encoding='utf-8')
print(OUT/'report.html')

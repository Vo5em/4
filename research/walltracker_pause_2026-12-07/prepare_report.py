"""Local verification and delivery only; no network or production changes."""
from pathlib import Path
import subprocess,json,hashlib,difflib,tempfile,zipfile,re
ROOT=Path(__file__).resolve().parents[2];OUT=Path(__file__).resolve().parent
def run(args):return subprocess.run(args,cwd=ROOT,capture_output=True,check=True).stdout
def text(path):return path.read_text(encoding='utf-8-sig')
def sha(path):return hashlib.sha256(path.read_bytes()).hexdigest()
def save(name,obj):(OUT/name).write_text(json.dumps(obj,ensure_ascii=False,indent=2),encoding='utf-8')
def main():
    tracked=run(['git','diff','--name-only']).decode().splitlines()
    assert set(tracked)=={'script/wall_tracker.py','script/market_data.py','script/engine.py'},tracked
    protected=['script/strategies.py','script/atr_geometry.py','script/false_breakout_atr_reference.json',
        'script/false_breakout_timeout.py','script/trade_manager.py','script/trade_levels.py','script/settings.py']
    for path in protected:
        assert run(['git','show','HEAD:'+path]).replace(b'\r\n',b'\n')==(ROOT/path).read_bytes().replace(b'\r\n',b'\n'),path
    full=text(OUT/'final_postgres_suite.txt');focused=text(OUT/'pause_tests.txt')
    assert re.search(r'Ran 432 tests',full) and re.search(r'^OK$',full,re.M)
    assert re.search(r'Ran 18 tests',focused) and re.search(r'^OK$',focused,re.M)
    assert not (ROOT/'research/atr_implementation_2026-12-07/pg_test_data/postmaster.pid').exists()
    pg=json.loads(text(OUT/'postgres_receipt.json'));assert pg['port']==65439 and pg['closed']==pg['symbols']==15
    new='tests/test_wall_tracker_atr_pause.py';content=(ROOT/new).read_text(encoding='utf-8')
    if not content.endswith('\n'):content+='\n';(ROOT/new).write_text(content,encoding='utf-8')
    patch=run(['git','diff','--binary']).decode('utf-8')
    patch+='diff --git a/'+new+' b/'+new+'\nnew file mode 100644\n'
    patch+=''.join(difflib.unified_diff([],content.splitlines(keepends=True),fromfile='/dev/null',tofile='b/'+new))
    (OUT/'changes.patch').write_text(patch,encoding='utf-8',newline='\n')
    target=Path(tempfile.mkdtemp(prefix='patch_check_',dir=OUT))
    for path in tracked:
        p=target/path;p.parent.mkdir(parents=True,exist_ok=True);p.write_bytes(run(['git','show','HEAD:'+path]))
    prefix=target.relative_to(ROOT).as_posix()
    run(['git','apply','--check','--directory='+prefix,str(OUT/'changes.patch')])
    run(['git','apply','--directory='+prefix,str(OUT/'changes.patch')])
    for path in tracked+[new]:
        assert (target/path).read_bytes().replace(b'\r\n',b'\n')==(ROOT/path).read_bytes().replace(b'\r\n',b'\n')
    receipt={'baseline_commit':run(['git','rev-parse','HEAD']).decode().strip(),
        'tests_passed':432,'tests_skipped':0,'new_pause_tests_passed':18,'postgres':pg,
        'test_cluster_stopped':True,'patch_forward_apply':'PASS',
        'changed_runtime_files':tracked,'protected_files_unchanged':protected,
        'production_database_changed':False,'deployment_or_VPS_restart':False,
        'sha256':{p:sha(ROOT/p) for p in tracked+[new]}}
    save('verification.json',receipt)
    report='''Исправление паузы квалификации WallTracker,07.12.2026

Изменены:
script/wall_tracker.py — различение проверенного результата и неизвестной
квалификации, заморозка подтверждённого времени, повторная проверка критериев.
script/market_data.py — передаётNone в WallTracker при отсутствии ATR;
проверяет актуальность геометрии также после Scanner; собирает только
свидетельство непрерывности прежних критериев во время паузы.
script/engine.py — показывает недоступность отдельно от отсутствия стен;
не освобождает ручные блокировки из-за неизвестной квалификации.
tests/test_wall_tracker_atr_pause.py —18 новых регрессионных тестов.

Контракт:
WallTracker.update([]) — Scanner достоверно проверил, кандидатов нет.
WallTracker.update(None) — проверка квалификации недоступна.
ПриNone новые стены не создаются, время не начисляется, старое время
не обнуляется из-за самого факта задержки. Стена не выдаётся какSTABLE,
пока не выполнена повторная проверка. Диагностический статусQUALIFICATION_PAUSED.
Учёт времени консервативный: сохраняется время до последней подтверждённой
проверки, интервал ожидания до восстановления не засчитывается.

Что подтверждается в паузе:
Полный синхронизированный стакан позволяет проверить физическое наличие
уровня, его размер и точный агрессивный поток. Если уровень реально исчез,
выполняется прежняя классификацияREMOVED/CONSUMED. На непроверенном стакане
исчезновение не выводится из отсутствия записи.
Предыдущие Scanner-предикаты проверяются на каждом наблюдаемом снимке
отдельно: прежний радиус, прежниеmin ratio/notional, текущие цена и медиана
стороны. Это только доказательство непрерывности старой истории, а не
использование устаревшей геометрии для допуска новых сценариев.
Во время этой проверки времяSTABLE всё равно заморожено.

После свежегоATR:
НовыйScanner заново проверяет текущую геометрию. Совпадениеgeometry_id
само по себе не даётSTABLE; изменениеgeometry_id само по себе не требует
сброса, если Scanner-предикаты полностью прежние и их непрерывность подтверждена.
При изменениирадиуса/min ratio/min notional/поколения стакана старую
квалификацию под новыеусловия не переносим: начинаем с нуля.
Если во время паузы наблюдался провал прежнегоratio/объёма/дистанции,
пропала проверяемость данных или непрерывность иначе не доказана — также
новый отсчёт. Старыеrawснимки для честного пересчёта прошлого не сохраняются.
При тихом разрыве без промежуточного подтверждения старыйATR не продолжает
выдаватьSTABLE; восстановление консервативно начинает новую квалификацию.
wall_id/first_seen_at при паузе и смене критериев не меняются, что сохраняет
идентичность существующихсигналов. Фактическое исчезновение завершает lifecycle
обычным способом; новый уровень после возврата начинает новую историю.

Совместимость:
Списокcandidates в выходе анализатора остаётсясписком допусков для текущего
Engine. При недоступности онпуст, но qualification_available=False явно
отличает это от проверенногоотрицательного результата. В самWallTracker
передаётсяNone. Благодаряэтому старые сценарии продолжают получать рыночные
события и не останавливают1→2→1 из-за отсутствияATR. ПровереноPENDING→OPEN→CLOSED
во времяпаузы: ATR metadata иPoint1/2 сохранены, новых сценариевнет.

Проверки:
432 теста успешно,0 пропущено. Включены все PostgreSQL opt-in тесты на
отдельной локальнойatr_geometry_test (localhost:65439), не cryptobase.
Отдельный тестовыйPostgreSQL18.4 остановлен после прогона.
18 новыхтестов покрывают границу5m, закрытие свечиво времяScanner, REST-delay,
ошибкуATR внутри свечи, восстановление с прежними критериями, сменуscale,
сменуmin ratio/notional/поколения, проверенное[], физическоеисчезновение,
consumed flow бездвойногоучёта, неизвестныйстакан, кратковременныйпровалratio
и медианы, тихуюутрату актуальности, монотонныйноль, отсутствие начальногоATR,
сохранение и исполнениесуществующегоPENDING без изменениягеометрии.
changes.patch проверен применением к отдельнымкопиям текущегоHEAD.

Не изменены: FalseBreakout, формулаATR/referenceJSON,600s/900s, TP/SL,
порогSTABLE,прочие торговыенастройки и существующиесделки.
Стратегические/ATR/исполнительныемодули отдельно сверены сHEAD по содержимому.
SQL-схема/производственнаяБД не менялись, VPS не использовался, deployment
и restart production не выполнялись.

Особенность: при фактическойсменеscale полноценный старыйSTABLE под новую
геометрию автоматически не переносится. Это корректный сброс по изменившимся
критериям, а не прежнийложный сброс от техническойпаузы.
'''
    # Keep the prose readable; numeric protocol identifiers intentionally compact.
    replacements={'Изменениирадиуса':'изменении радиуса','новыеусловия':'новые условия',
        'rawснимки':'raw-снимки','существующихсигналов':'существующих сигналов',
        'остаётсясписком':'остаётся списком','онпуст':'он пуст','проверенногоотрицательного':'проверенного отрицательного',
        'самWallTracker':'сам WallTracker','Благодаряэтому':'Благодаря этому','времяпаузы':'время паузы',
        'сценариевнет':'сценариев нет','отдельной локальнойatr_geometry_test':'отдельной локальной atr_geometry_test',
        'тестовыйPostgreSQL':'тестовый PostgreSQL','новыхтестов':'новых тестов',
        'свечиво':'свечи во','начальногоATR':'начального ATR','существующегоPENDING':'существующего PENDING',
        'изменениягеометрии':'изменения геометрии','отдельнымкопиям':'отдельным копиям',
        'порогSTABLE':'порог STABLE','прочие торговыенастройки':'прочие торговые настройки',
        'существующиесделки':'существующие сделки','производственнаяБД':'производственная БД',
        'фактическойсменеscale':'фактической смене scale','старыйSTABLE':'старый STABLE',
        'прежнийложный':'прежний ложный','техническойпаузы':'технической паузы'}
    for a,b in replacements.items():report=report.replace(a,b)
    (OUT/'report.txt').write_text(report,encoding='utf-8')
    (OUT/'.gitignore').write_text('patch_check*/\n__pycache__/\nlogs/\n*.zip\n',encoding='utf-8')
    deliver=['report.txt','verification.json','changes.patch','pause_tests.txt','final_postgres_suite.txt','postgres_receipt.json']
    dest=OUT/'walltracker_pause_review.zip'
    with zipfile.ZipFile(dest,'w',zipfile.ZIP_DEFLATED) as z:
        for p in deliver:z.write(OUT/p,p)
        for p in tracked+[new]:z.write(ROOT/p,'code/'+p)
    with zipfile.ZipFile(dest) as z:assert z.testzip() is None
    save('bundle_receipt.json',{'bytes':dest.stat().st_size,'sha256':sha(dest),'CRC':'PASS'})
    print(json.dumps({'tests':432,'pause_tests':18,'skipped':0,'patch':'PASS','review_bundle_bytes':dest.stat().st_size}))
if __name__=='__main__':main()

Локальная реализация ATR B,07.12.2026.
Начните с report.html. Все414 тестов пройдены, включая настоящую PostgreSQL.
Полный лог:full_postgres_suite.txt. postgres_receipt.json подтверждает15 пар,
15 CLOSED и15ATR snapshots в atr_geometry_test localhost:65439.
Тестовый кластер вpg_test_data остановлен, рабочаяcryptobase не использовалась.
Никакихproduction deployment/restart/SQL изменений не было.

changes.patch — все изменения и новыефайлы. Патч проверен forwardapply к baseline.
baseline_code.zip — исходныйgit archive (~398MB), SHA/CRC вbaseline.json.
drain_before_rollback.patch — НЕ применён, исключительно будущий безопасный drain
после отдельногоразрешения. ROLLBACK.txt описываетусловияотката.
Версию B нельзя просто заменитьстарымкодом, покаестьактивныеATR сценарии.
reference_verification.json подтверждаетсовпадение всех15 R и исходныхнастроек
с утверждённымисследованием30.11.2026МСК. Ничего не подбиралось заново.

Применение новойверсии наVPS требует отдельногоразрешения. Миграции не требуется.
ФактическиеATR/scale/полнаягеометрия вstrategy_metadata.scenario.atr_geometry.
ТочныеTP/SL-bps надо читатьизJSON:Numeric(18,8) колонки округляютпроекцию.
ИзменениястарыхгеометрическихполейадминкинепереопределяютversionedreferenceJSON.

Проверки локально: PYTHONPATH=кореньпроекта; DATABASE_URL указываетТОЛЬКО на
изолированную*_test БД localhost:65439; ATR_TEST_DATABASE_URL и
LEVEL_SNAPSHOT_TEST_DATABASE_URL равныему; RUN_POSTGRES_INTEGRATION=1;
python -m unittest discover -s tests
Вне PostgreSQL opt-in тесты пропускаются. Не устанавливатьэтипеременные наproduction.
Подготовленныйтестовыйкластер не запущенавтоматическипри импорте/старте приложения.
В коде тестов и в PostgreSQL остаются лишь синтетические рыночные данные.

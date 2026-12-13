"""Start/stop a task-owned disposable local test cluster; no production."""
from pathlib import Path
import os,subprocess,sys
ROOT=Path(__file__).resolve().parents[2];OUT=Path(__file__).resolve().parent
BIN=Path('C:/Program Files/PostgreSQL/18/bin');DATA=(OUT/'pg_data').resolve()
def command(args,name):
    with (OUT/name).open('wb') as f:
        p=subprocess.run(args,stdout=f,stderr=f,timeout=180,creationflags=subprocess.CREATE_NO_WINDOW,cwd=ROOT)
    if p.returncode:raise RuntimeError(name+': '+(OUT/name).read_text(errors='replace')[-2500:])
def main():
    assert DATA.parent==OUT and DATA.is_relative_to(ROOT/'research')
    if not (DATA/'PG_VERSION').exists():
        command([str(BIN/'initdb.exe'),'-D',str(DATA),'-U','atr_test_admin','-A','trust','--encoding=UTF8','--locale=C'],'postgres_init.log')
    assert (DATA/'PG_VERSION').read_text().strip()=='18'
    started=False
    try:
        command([str(BIN/'pg_ctl.exe'),'-D',str(DATA),'-l',str(OUT/'postgres_server.log'),'-o','-p 65439 -h 127.0.0.1 -c max_connections=20','-w','-t','20','start'],'postgres_start.log');started=True
        command([str(BIN/'psql.exe'),'-h','127.0.0.1','-p','65439','-U','atr_test_admin','-d','postgres','-At','-c',"SELECT current_setting('data_directory'),inet_server_port(),current_database();"],'postgres_identity.txt')
        identity=(OUT/'postgres_identity.txt').read_text().strip().split('|')
        assert Path(identity[0]).resolve()==DATA and identity[1:]==['65439','postgres'],identity
        command([str(BIN/'psql.exe'),'-h','127.0.0.1','-p','65439','-U','atr_test_admin','-d','postgres','-At','-c',"SELECT datname FROM pg_database WHERE datname='atr_geometry_test'"],'test_database_check.txt')
        if not (OUT/'test_database_check.txt').read_text().strip():
            command([str(BIN/'createdb.exe'),'-h','127.0.0.1','-p','65439','-U','atr_test_admin','atr_geometry_test'],'postgres_createdb.log')
        os.environ['DATABASE_URL']='postgresql+asyncpg://atr_test_admin@127.0.0.1:65439/atr_geometry_test'
        os.environ['ATR_TEST_DATABASE_URL']=os.environ['DATABASE_URL']
        command([sys.executable,'-B','-m','unittest','tests.test_false_breakout_time30','tests.test_atr_exits','-v'],'postgres_tests.log')
        print('Targeted engine/PostgreSQL tests passed.')
        command([sys.executable,'-B','-m','unittest','discover','-s','tests'],'full_tests.log')
        print('Full test suite passed.')
    finally:
        if started:command([str(BIN/'pg_ctl.exe'),'-D',str(DATA),'-m','fast','-w','stop'],'postgres_stop.log')
if __name__=='__main__':main()

"""Manage only this task's isolated local PostgreSQL; never production."""
import argparse
from pathlib import Path
import subprocess

ROOT=Path(__file__).resolve().parents[2]
FOLDER=Path(__file__).resolve().parent/'test_postgres'
DATA=FOLDER/'data'
BIN=Path(r'C:\Program Files\PostgreSQL\18\bin')


def run(name,args):
    # A background postgres can inherit PIPE handles on Windows. Use a file
    # so waiting for the launcher never waits for the server to close a pipe.
    logfile=FOLDER/(name+'.output.log')
    with logfile.open('wb') as output:
        result=subprocess.run([str(BIN/name),*args],stdout=output,stderr=subprocess.STDOUT,
                              timeout=60,creationflags=subprocess.CREATE_NO_WINDOW)
    print(logfile.read_text(encoding='utf-8',errors='replace'))
    if result.returncode:
        raise SystemExit(result.returncode)


def main():
    parser=argparse.ArgumentParser()
    parser.add_argument('action',choices=('start','stop'))
    args=parser.parse_args()
    if not DATA.resolve().is_relative_to(ROOT.resolve()) or DATA.parent!=FOLDER:
        raise ValueError('Invalid isolated data directory')
    if args.action=='stop':
        run('pg_ctl.exe',['-D',str(DATA),'-m','fast','-w','stop'])
        return
    if not (DATA/'PG_VERSION').exists():
        run('initdb.exe',['-D',str(DATA),'-U','snapshot_test','-A','trust','--encoding=UTF8','--locale=C'])
    if (DATA/'postmaster.pid').exists():
        checked=subprocess.run([str(BIN/'pg_ctl.exe'),'-D',str(DATA),'status'],
                               stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,
                               creationflags=subprocess.CREATE_NO_WINDOW,timeout=10)
        if checked.returncode!=3:
            raise ValueError('Test cluster running or status unknown; refusing second instance')
        # PostgreSQL itself handles its verified stale pid file on startup.
    run('pg_ctl.exe',['-D',str(DATA),'-l',str(FOLDER/'server.log'),'-o','-p 55436 -h 127.0.0.1 -c max_connections=20','-t','20','-w','start'])
    run('createdb.exe',['-h','127.0.0.1','-p','55436','-U','snapshot_test','level_snapshot_test'])
    print('Isolated test URL: postgresql+asyncpg://snapshot_test@127.0.0.1:55436/level_snapshot_test')


if __name__=='__main__':
    main()

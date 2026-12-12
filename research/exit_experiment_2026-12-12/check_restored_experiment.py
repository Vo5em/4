"""Read-only proof: real restored history remains legacy, new cohort is zero."""
import asyncio,json,os
from pathlib import Path
os.environ.setdefault('DATABASE_URL','postgresql+asyncpg://atr_test_admin@127.0.0.1:65439/atr_geometry_test')
import asyncpg
from database import request as repository
from script.trade_manager import TradeManager
from script.settings import TradingSettings

OUT=Path(__file__).resolve().parent
async def main():
    c=await asyncpg.connect(host='127.0.0.1',port=65439,user='atr_test_admin',
        database='exit_experiment_backup_20261212_test',
        server_settings={'default_transaction_read_only':'on','TimeZone':'UTC'})
    try:
        results=[]
        for sql in (OUT/'experiment_queries.sql').read_text(encoding='utf-8').split(';'):
            if sql.strip():results.append([dict(r) for r in await c.fetch(sql)])
        runtime=dict(await c.fetchrow('SELECT * FROM public.runtime_state'))
        def decode(row):
            d=dict(row)
            if isinstance(d.get('strategy_metadata'),str):d['strategy_metadata']=json.loads(d['strategy_metadata'])
            for k,v in d.items():
                if type(v).__name__=='Decimal':d[k]=float(v)
            return d
        trades=[decode(row) for row in await c.fetch('SELECT * FROM public.virtual_trades ORDER BY id')]
        manager=TradeManager(TradingSettings(stake_usdt=float(runtime['stake_usdt']),
            initial_balance_usdt=float(runtime['initial_balance_usdt']),max_open_trades=runtime['max_open_trades'],
            leverage=float(runtime['default_leverage']),false_breakout_exit_experiment_id='FB_ATR_NET72_20261212_V1'))
        manager.restore_state(trades,float(runtime['balance_usdt']))
        stats=manager.get_statistics()
        assert len(manager.trades)==65 and stats['closed_trades']==0 and stats['total_profit_usdt']==0
        assert stats['balance_usdt']==float(runtime['balance_usdt'])
        proof={'database':'isolated local restored copy','read_only':True,'query_results':results,'statistics':stats}
        (OUT/'restored_experiment_proof.json').write_text(json.dumps(proof,default=str,indent=2),encoding='utf-8')
        print(json.dumps({'history':len(trades),'experiment_closed':stats['closed_trades'],
            'experiment_net':stats['total_profit_usdt'],'wallet':stats['balance_usdt']}))
    finally:await c.close()
if __name__=='__main__':asyncio.run(main())

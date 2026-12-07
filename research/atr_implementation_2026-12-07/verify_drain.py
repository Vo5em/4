"""Exercise the un-applied rollback-drain preview on test engines only."""
import sys,importlib.util,json,types
from pathlib import Path
ROOT=Path(__file__).resolve().parents[2];sys.path.insert(0,str(ROOT))
from tests.test_atr_geometry import ATRHarness,Clock
OUT=Path(__file__).resolve().parent
def main():
    spec=importlib.util.spec_from_file_location('script._atr_drain_preview',OUT/'rollback_drain_preview.py')
    module=importlib.util.module_from_spec(spec);sys.modules[spec.name]=module;spec.loader.exec_module(module)
    module.datetime=Clock
    helper=ATRHarness();helper.setUp()
    def install(engine):
        strategy=engine.strategy_registry.get_enabled({'false_breakout'})[0]
        strategy.evaluate_with_diagnostics=types.MethodType(module.FalseBreakoutStrategy.evaluate_with_diagnostics,strategy)
    try:
        e,w,g,_=helper.engine();install(e);helper.tick(e,w,99.9)
        assert not e.export_strategy_states('BTCUSDT')['false_breakout']['scenarios']
        e,w,g,_=helper.engine();pending,sc=helper.pending(e,w);install(e)
        helper.tick(e,w,sc['point_2']);helper.tick(e,w,sc['point_1']);opened,=e.trade_manager.get_open_trades()
        helper.tick(e,w,opened['take_profit']);assert opened['status']=='closed'
        newer={**w,'first_seen_at':'new-wall-during-drain'};helper.tick(e,newer,99.9)
        assert e.export_strategy_states('BTCUSDT')['false_breakout']['counters']['created']==1
        assert len(e.trade_manager.trades)==1 and e.trade_manager.trades[0]['status']=='closed'
        data={'new_admissions_blocked':True,'existing_ATR_PENDING_opens_and_closes':True,'no_new_cancelled_rows':True,'patch_applied_to_working_code':False}
        (OUT/'drain_verification.json').write_text(json.dumps(data,indent=2));print(data)
    finally:helper.doCleanups()
if __name__=='__main__':main()

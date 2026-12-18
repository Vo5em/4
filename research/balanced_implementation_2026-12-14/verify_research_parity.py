"""Compare shipped Decimal exits against 508 saved first-touch replay outcomes.

No refit, new market requests, bot startup, database access or order execution.
"""
from pathlib import Path
import sys,json,gzip
from decimal import Decimal
ROOT=Path(__file__).resolve().parents[2];sys.path.insert(0,str(ROOT))
from script.atr_exits import CONFIG,BALANCED,policy_levels,validate_policy_risk
from script.trade_levels import estimate_trade_outcomes
OUT=Path(__file__).resolve().parent
def main():
    prior=ROOT/'research/quarter_recovery_2026-12-14'
    rows=json.loads((prior/'inputs.json').read_text());values={int(k):v for k,v in json.loads(gzip.decompress((prior/'selected_outcomes.json.gz').read_bytes()))['balanced'].items()}
    results=[];total=0;bad=[];byid={r['id']:r for r in rows}
    for r in rows:
        if r['id'] not in values:continue
        p={'strategy_revision':BALANCED,'k_tp':CONFIG['pairs'][r['symbol']][0],'k_sl':CONFIG['pairs'][r['symbol']][1],'atr_price':str(r['atr_price']),'tp_cap_bps':'150','max_planned_sl_loss_usdt':'30','roundtrip_fee_bps':'7.2'}
        levels=policy_levels(p,side=r['side'],entry_price=r['fill'],tick_size=r['tick']);validate_policy_risk(p,levels,side=r['side'],notional=750,fee_rate='.00036')
        old=values[r['id']]
        assert float(levels['take_profit'])==old['tp_price'],r['id']
        assert float(levels['stop_loss'])==old['sl_price'],r['id']
        # Exact same barriers imply the same retained first-touch envelopes.
        m=estimate_trade_outcomes(side=r['side'],entry_price=r['fill'],take_profit_price=levels['take_profit'],stop_loss_price=levels['stop_loss'],position_notional_usdt=750,taker_fee_rate='.00036')
        chosen=min(old['outcomes'],key=lambda x:x['net']);pnl=m['tp_net_pnl_usdt'] if chosen['reason']=='TP' else m['sl_net_pnl_usdt']
        error=float(pnl)-old['lower'];assert abs(error)<1e-8,r['id'];total+=float(pnl)
        results.append({'id':r['id'],'symbol':r['symbol'],'Net':float(pnl),'error':error})
    accepted=json.loads((prior/'one_open_control.json').read_text())['balanced']['accepted_ids'];gated=sum(t['Net'] for t in results if t['id'] in accepted)
    assert len(results)==508;assert abs(total-477.51433435758764)<1e-8;assert len(accepted)==371;assert abs(gated-350.88479248374273)<1e-8
    output={'passed':True,'n':508,'pairs':13,'barriers_exactly_equal':508,'net':total,'max_net_error':max(abs(r['error']) for r in results),'synthetic_one_OPEN':{'accepted':371,'Net':gated},'limitations':'Saved research first-touch envelopes reused after exact barrier equality; not a replay of Scanner or production LastPrice ticker execution. Production fills at observed quote, not barrier; existing legacy scenarios retain their exits.','rows':results}
    (OUT/'research_parity.json').write_text(json.dumps(output,ensure_ascii=False,indent=2),encoding='utf-8');print(json.dumps({k:v for k,v in output.items() if k!='rows'},ensure_ascii=False))
if __name__=='__main__':main()

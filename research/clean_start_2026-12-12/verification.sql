-- Read-only post-reset check; run before enabling new entries.
SELECT id, balance_usdt, initial_balance_usdt, engine_mode, initialized,
       stake_usdt, default_leverage, max_open_trades, cancelled_trade_count,
       last_cancelled_cleanup_at, last_cancelled_cleanup_deleted
FROM public.runtime_state;

SELECT count(*) AS trades,
       count(*) FILTER (WHERE status='open') AS open,
       count(*) FILTER (WHERE status='pending') AS pending,
       count(*) FILTER (WHERE status='cancelled') AS cancelled,
       count(*) FILTER (WHERE status='closed') AS closed,
       coalesce(sum(profit_usdt) FILTER (WHERE status='closed'),0) AS net_pnl,
       coalesce(sum(entry_fee_usdt),0)+coalesce(sum(exit_fee_usdt),0) AS fees,
       coalesce(sum(stake_usdt) FILTER (WHERE status='open'),0) AS reserved_margin,
       count(*) FILTER (WHERE status='closed' AND profit_usdt>0) AS wins,
       count(*) FILTER (WHERE status='closed' AND profit_usdt<0) AS losses,
       coalesce(100.0*count(*) FILTER (WHERE status='closed' AND profit_usdt>0)
                /nullif(count(*) FILTER (WHERE status='closed'),0),0) AS win_rate_percent
FROM public.virtual_trades;

SELECT symbol, enabled_strategy_ids, version, strategy_state
FROM public.pair_strategy_configs;

SELECT count(*) AS manual_blocks FROM public.manual_plan_blocks;

SELECT count(*) AS saved_scenarios
FROM public.pair_strategy_configs p,
     LATERAL jsonb_each(coalesce(p.strategy_state::jsonb->'false_breakout'->'scenarios','{}'::jsonb)) sc;

-- PF is undefined without losses/trades; this empty-history acceptance query
-- displays 0 for an empty sample, NULL for an actual sample without losses.
WITH pnl AS (
 SELECT count(*) n,
        coalesce(sum(profit_usdt) FILTER (WHERE profit_usdt>0),0) profit,
        coalesce(-sum(profit_usdt) FILTER (WHERE profit_usdt<0),0) loss
 FROM public.virtual_trades WHERE status='closed'
)
SELECT CASE WHEN n=0 THEN 0 ELSE profit/nullif(loss,0) END AS profit_factor FROM pnl;

WITH curve AS (
 SELECT id,closed_at,1000+sum(profit_usdt) OVER (ORDER BY closed_at,id) equity
 FROM public.virtual_trades WHERE status='closed'
), dd AS (
 SELECT greatest(1000,max(equity) OVER (ORDER BY closed_at,id))-equity drawdown FROM curve
)
SELECT coalesce(max(drawdown),0) AS max_closed_drawdown_usdt FROM dd;

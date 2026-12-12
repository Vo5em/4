-- Read-only. No schema changes and no historical backfill.
-- Edit the ID in this CTE to select another experiment.
WITH selected(experiment_id) AS (VALUES ('FB_ATR_NET72_20261212_V1'::text))
SELECT selected.experiment_id,
       count(t.id) FILTER (WHERE t.status = 'closed') AS closed,
       count(t.id) FILTER (WHERE t.status = 'open') AS open,
       count(t.id) FILTER (WHERE t.status = 'pending') AS pending,
       coalesce(sum(t.profit_usdt) FILTER (WHERE t.status = 'closed'), 0) AS net_pnl_usdt
FROM selected
LEFT JOIN public.virtual_trades t
  ON t.strategy_metadata #>> '{scenario,experiment_id}' = selected.experiment_id
GROUP BY selected.experiment_id;

SELECT coalesce(strategy_metadata #>> '{scenario,experiment_id}', 'LEGACY') AS cohort,
       status, count(*) AS trades, sum(profit_usdt) AS net_pnl_usdt
FROM public.virtual_trades
GROUP BY 1, 2 ORDER BY 1, 2;

SELECT id, symbol, side, status, created_at, opened_at, closed_at,
       entry_price, entry_fill_price, take_profit, stop_loss, profit_usdt,
       strategy_metadata #>> '{scenario,experiment_id}' AS experiment_id,
       strategy_metadata #>> '{scenario,exit_policy,k_tp}' AS k_tp,
       strategy_metadata #>> '{scenario,exit_policy,k_sl}' AS k_sl,
       strategy_metadata #>> '{scenario,exit_policy,atr_price}' AS frozen_atr_price,
       strategy_metadata #>> '{scenario,exit_policy,geometry_id}' AS geometry_id,
       strategy_metadata #>> '{scenario,exit_policy,config_sha256}' AS config_sha256,
       position_notional_usdt, applied_fee_rate, entry_fee_usdt, exit_fee_usdt,
       historical_level_price, historical_level_type, historical_level_status
FROM public.virtual_trades
WHERE strategy_metadata #>> '{scenario,experiment_id}' = 'FB_ATR_NET72_20261212_V1'
ORDER BY id DESC;

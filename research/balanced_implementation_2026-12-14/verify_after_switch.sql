-- Only reads. Execute in pgAdmin Query Tool; no migration is required.
BEGIN TRANSACTION READ ONLY;
SELECT stake_usdt, default_leverage, max_open_trades, engine_mode
FROM public.runtime_state WHERE id = 1;

SELECT id, symbol, side, status, opened_at, entry_fill_price,
       take_profit, stop_loss,
       strategy_metadata->>'exit_strategy_version' AS recorded_exit_strategy_version,
       strategy_metadata #>> '{scenario,exit_policy,strategy_revision}' AS frozen_exit_version,
       strategy_metadata #>> '{scenario,exit_policy,max_holding_seconds}' AS max_holding_seconds,
       strategy_metadata #>> '{scenario,exit_policy,k_tp}' AS k_tp,
       strategy_metadata #>> '{scenario,exit_policy,k_sl}' AS k_sl,
       strategy_metadata #>> '{scenario,exit_policy,atr_price}' AS frozen_atr_price,
       strategy_metadata #>> '{scenario,exit_policy,tp_cap_bps}' AS tp_cap_bps
FROM public.virtual_trades
WHERE status IN ('open', 'pending')
ORDER BY id;

SELECT id, symbol, status, close_reason, profit_usdt,
       strategy_metadata->>'exit_strategy_version' AS recorded_exit_strategy_version,
       strategy_metadata #>> '{scenario,exit_policy,strategy_revision}' AS frozen_exit_version
FROM public.virtual_trades
ORDER BY id DESC LIMIT 30;
ROLLBACK;

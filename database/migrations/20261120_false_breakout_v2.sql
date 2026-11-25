-- Additive only: preserve existing pair config, OPEN/PENDING trades, and history.
ALTER TABLE trading_pairs
    ADD COLUMN IF NOT EXISTS false_breakout_v2_share_bps INTEGER NOT NULL DEFAULT 0;
ALTER TABLE trading_pairs
    ADD COLUMN IF NOT EXISTS false_breakout_v2_reclaim_candles INTEGER NOT NULL DEFAULT 2;
ALTER TABLE virtual_trades
    ADD COLUMN IF NOT EXISTS strategy_metadata JSON;

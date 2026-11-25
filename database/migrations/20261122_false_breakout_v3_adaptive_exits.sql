-- Additive, disabled-by-default settings for the local V3 experiment.
-- Applying this migration is a separate deployment action and is not performed here.
ALTER TABLE trading_pairs
    ADD COLUMN IF NOT EXISTS false_breakout_v3_adaptive_share_bps INTEGER NOT NULL DEFAULT 0;
ALTER TABLE trading_pairs
    ADD COLUMN IF NOT EXISTS false_breakout_adaptive_offset_bps NUMERIC(18,8) NOT NULL DEFAULT 3.0;
ALTER TABLE trading_pairs
    ADD COLUMN IF NOT EXISTS false_breakout_adaptive_min_take_profit_bps NUMERIC(18,8) NOT NULL DEFAULT 12.0;
ALTER TABLE trading_pairs
    ADD COLUMN IF NOT EXISTS false_breakout_adaptive_min_net_rr NUMERIC(18,8) NOT NULL DEFAULT 0.75;

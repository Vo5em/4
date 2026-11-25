-- MANUAL ONLY: apply separately with explicit production approval.
-- Nullable columns, no defaults/backfill: all existing rows remain NULL.
-- A short lock timeout aborts safely if the table is busy; retry later.
BEGIN;
SET LOCAL lock_timeout = '3s';
SET LOCAL statement_timeout = '30s';

ALTER TABLE public.virtual_trades
    ADD COLUMN IF NOT EXISTS historical_level_price NUMERIC,
    ADD COLUMN IF NOT EXISTS historical_level_type TEXT,
    ADD COLUMN IF NOT EXISTS historical_level_status TEXT,
    ADD COLUMN IF NOT EXISTS historical_level_detected_at TIMESTAMPTZ,
    ADD COLUMN IF NOT EXISTS wall_level_distance_bps NUMERIC;

COMMIT;

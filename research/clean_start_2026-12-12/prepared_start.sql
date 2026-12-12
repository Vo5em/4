-- Separate, post-deployment step. NOT AUTHORIZED / NOT EXECUTED.
-- Run only after final backup, committed reset, code verification and zero-state receipt.
-- ALL application processes must still be stopped at this point.
BEGIN;
SET LOCAL lock_timeout='5s';
-- SET LOCAL bot.clean_start_authorized='start_clean_virtual';
-- SET LOCAL bot.clean_reset_database='cryptobase';
DO $start$
BEGIN
 IF current_setting('bot.clean_start_authorized',true) IS DISTINCT FROM 'start_clean_virtual'
    OR current_setting('bot.clean_reset_database',true) IS DISTINCT FROM current_database() THEN
    RAISE EXCEPTION 'Clean trading start not authorized';
 END IF;
 LOCK TABLE public.runtime_state,public.virtual_trades,public.manual_plan_blocks,
            public.pair_strategy_configs IN ACCESS EXCLUSIVE MODE;
 IF (SELECT count(*) FROM public.runtime_state)<>1
    OR (SELECT count(*) FROM public.pair_strategy_configs)<>15
    OR EXISTS (SELECT 1 FROM public.virtual_trades)
    OR EXISTS (SELECT 1 FROM public.manual_plan_blocks)
    OR EXISTS (SELECT 1 FROM public.pair_strategy_configs WHERE strategy_state::jsonb<>'{}'::jsonb)
    OR NOT EXISTS (SELECT 1 FROM public.runtime_state WHERE id=1 AND engine_mode='stopped'
                   AND initialized AND balance_usdt=1000 AND initial_balance_usdt=1000
                   AND cancelled_trade_count=0) THEN
    RAISE EXCEPTION 'Database is no longer in the verified clean state';
 END IF;
 UPDATE public.runtime_state SET engine_mode='running',updated_at=transaction_timestamp() WHERE id=1;
END;
$start$;
-- Only the separately authorized execution copy may commit.
ROLLBACK;

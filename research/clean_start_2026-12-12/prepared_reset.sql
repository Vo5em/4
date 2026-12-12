-- PREPARATION ONLY: no production execution authorized yet.
-- All writers must be stopped; a NEW full archive must be restore-verified first.
-- Execute in ONE transaction. Default terminator is ROLLBACK for review.
-- The approved executor must compare locked rows with the FINAL archive manifest.
BEGIN;
SET LOCAL lock_timeout = '5s';
SET LOCAL statement_timeout = '60s';
SET LOCAL TIME ZONE 'UTC';
-- Set these ONLY in the reviewed execution copy after approval and backup:
-- SET LOCAL bot.clean_reset_authorized = 'clean_virtual_1000';
-- SET LOCAL bot.clean_reset_database = 'cryptobase';

DO $reset$
DECLARE
    tables text[];
    pairs_before jsonb;
    configs_before jsonb;
    runtime_before jsonb;
    prices_before jsonb;
    changes_before jsonb;
    touched integer;
BEGIN
    IF current_setting('bot.clean_reset_authorized', true) IS DISTINCT FROM 'clean_virtual_1000'
       OR current_setting('bot.clean_reset_database', true) IS DISTINCT FROM current_database() THEN
        RAISE EXCEPTION 'Reset not authorized for this database';
    END IF;
    SELECT array_agg(tablename::text ORDER BY tablename) INTO tables
      FROM pg_tables WHERE schemaname='public';
    IF tables IS DISTINCT FROM ARRAY['manual_plan_blocks','market_prices','pair_strategy_configs',
                                    'runtime_state','strategy_change_events','trading_pairs','virtual_trades'] THEN
        RAISE EXCEPTION 'Unexpected tables: dependency audit required';
    END IF;
    -- Explicit locks fail promptly instead of racing other writers.
    LOCK TABLE public.manual_plan_blocks, public.market_prices, public.pair_strategy_configs,
               public.runtime_state, public.strategy_change_events, public.trading_pairs,
               public.virtual_trades IN ACCESS EXCLUSIVE MODE;
    IF EXISTS (SELECT 1 FROM pg_stat_activity
               WHERE datname=current_database() AND pid<>pg_backend_pid()
                 AND backend_type='client backend' AND state IS DISTINCT FROM 'idle') THEN
        RAISE EXCEPTION 'Other active/transactional database sessions remain';
    END IF;
    IF EXISTS (SELECT 1 FROM pg_constraint WHERE contype='f' AND
         ((confrelid='public.virtual_trades'::regclass AND conrelid<>'public.manual_plan_blocks'::regclass)
          OR confrelid='public.manual_plan_blocks'::regclass)) THEN
        RAISE EXCEPTION 'Unexpected trade references: dependency audit required';
    END IF;
    IF EXISTS (SELECT 1 FROM pg_trigger WHERE NOT tgisinternal AND tgrelid IN
        ('public.virtual_trades'::regclass,'public.manual_plan_blocks'::regclass,
         'public.pair_strategy_configs'::regclass,'public.runtime_state'::regclass)) THEN
        RAISE EXCEPTION 'Custom triggers require review before reset';
    END IF;
    IF (SELECT count(*) FROM public.trading_pairs)<>15
       OR (SELECT count(*) FROM public.pair_strategy_configs)<>15
       OR (SELECT count(*) FROM public.runtime_state)<>1
       OR NOT EXISTS (SELECT 1 FROM public.runtime_state WHERE id=1) THEN
        RAISE EXCEPTION 'Unexpected settings inventory';
    END IF;
    -- Only known transient FB state may be removed. Never erase unknown ATR/
    -- level/configuration keys if a later deployment starts persisting them here.
    IF EXISTS (SELECT 1 FROM public.pair_strategy_configs p,
        LATERAL jsonb_object_keys(p.strategy_state::jsonb) root(key)
        WHERE root.key<>'false_breakout') OR EXISTS (
        SELECT 1 FROM public.pair_strategy_configs p,
        LATERAL jsonb_object_keys(coalesce(p.strategy_state::jsonb->'false_breakout','{}'::jsonb)) field(key)
        WHERE field.key NOT IN ('scenarios','counters','ended_wall_lifecycles')) THEN
        RAISE EXCEPTION 'Unknown strategy-state keys: re-audit before clearing';
    END IF;
    SELECT jsonb_agg(to_jsonb(t) ORDER BY symbol) INTO pairs_before FROM public.trading_pairs t;
    SELECT jsonb_agg(to_jsonb(t)-'strategy_state' ORDER BY symbol) INTO configs_before FROM public.pair_strategy_configs t;
    SELECT to_jsonb(t)-ARRAY['balance_usdt','initial_balance_usdt','engine_mode','initialized',
        'cancelled_trade_count','last_cancelled_cleanup_at','last_cancelled_cleanup_deleted','updated_at']
      INTO runtime_before FROM public.runtime_state t WHERE id=1;
    SELECT coalesce(jsonb_agg(to_jsonb(t) ORDER BY symbol),'[]'::jsonb) INTO prices_before FROM public.market_prices t;
    SELECT coalesce(jsonb_agg(to_jsonb(t) ORDER BY id),'[]'::jsonb) INTO changes_before FROM public.strategy_change_events t;

    DELETE FROM public.manual_plan_blocks;
    DELETE FROM public.virtual_trades;
    UPDATE public.pair_strategy_configs SET strategy_state='{}'::json;
    UPDATE public.runtime_state
       SET balance_usdt=1000.00000000, initial_balance_usdt=1000.00000000,
           engine_mode='stopped', initialized=true,
           cancelled_trade_count=0, last_cancelled_cleanup_at=NULL,
           last_cancelled_cleanup_deleted=0, updated_at=transaction_timestamp()
     WHERE id=1;
    GET DIAGNOSTICS touched=ROW_COUNT;
    IF touched<>1 OR EXISTS (SELECT 1 FROM public.virtual_trades)
       OR EXISTS (SELECT 1 FROM public.manual_plan_blocks)
       OR EXISTS (SELECT 1 FROM public.pair_strategy_configs WHERE strategy_state::jsonb<>'{}'::jsonb)
       OR NOT EXISTS (SELECT 1 FROM public.runtime_state WHERE id=1
           AND balance_usdt=1000.00000000 AND initial_balance_usdt=1000.00000000
           AND engine_mode='stopped' AND initialized AND cancelled_trade_count=0
           AND last_cancelled_cleanup_at IS NULL AND last_cancelled_cleanup_deleted=0) THEN
        RAISE EXCEPTION 'Clean-start postconditions failed';
    END IF;
    IF pairs_before IS DISTINCT FROM (SELECT jsonb_agg(to_jsonb(t) ORDER BY symbol) FROM public.trading_pairs t)
       OR configs_before IS DISTINCT FROM (SELECT jsonb_agg(to_jsonb(t)-'strategy_state' ORDER BY symbol) FROM public.pair_strategy_configs t)
       OR runtime_before IS DISTINCT FROM (SELECT to_jsonb(t)-ARRAY['balance_usdt','initial_balance_usdt','engine_mode','initialized',
            'cancelled_trade_count','last_cancelled_cleanup_at','last_cancelled_cleanup_deleted','updated_at'] FROM public.runtime_state t WHERE id=1)
       OR prices_before IS DISTINCT FROM (SELECT coalesce(jsonb_agg(to_jsonb(t) ORDER BY symbol),'[]'::jsonb) FROM public.market_prices t)
       OR changes_before IS DISTINCT FROM (SELECT coalesce(jsonb_agg(to_jsonb(t) ORDER BY id),'[]'::jsonb) FROM public.strategy_change_events t) THEN
        RAISE EXCEPTION 'Protected settings/service data changed; rolling back';
    END IF;
END;
$reset$;
-- Replace only in the separately authorized execution copy, after all checks.
ROLLBACK;

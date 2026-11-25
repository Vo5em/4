-- pgAdmin Query Tool: replace the IDs below with the desired trade ID(s).
-- SELECT only; missing JSON keys return NULL.
BEGIN TRANSACTION READ ONLY;

SELECT
    id, symbol, side, status,
    opened_at AT TIME ZONE 'UTC' AS opened_at_utc,
    wall_price,
    entry_price AS planned_entry_price,
    entry_fill_price,
    (strategy_metadata #>> '{scenario,level_price}')::numeric
        AS historical_level_price,
    strategy_metadata #>> '{scenario,level_type}'
        AS historical_level_type,
    strategy_metadata #>> '{scenario,level_status}'
        AS historical_level_status,
    (strategy_metadata #>> '{scenario,level_distance_bps}')::numeric
        AS wall_level_distance_bps,
    strategy_metadata AS saved_metadata
FROM public.virtual_trades
WHERE id IN (14904, 1364, 3789)
ORDER BY id;

ROLLBACK;

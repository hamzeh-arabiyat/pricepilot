SELECT scenario, strategy, seed, revenue, contribution, gross_profit, units, stockout_rate,
       inventory_utilization
FROM strategy_results
WHERE model_run_id = (SELECT MAX(model_run_id) FROM strategy_results)
ORDER BY scenario, strategy, seed;

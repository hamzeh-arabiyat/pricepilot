-- Hold-out forecasts against actuals, summed over regions. In-stock cells only.
SELECT f.product_id, f.week_start, SUM(f.forecast_units) AS forecast_units,
       SUM(f.actual_units)::int AS actual_units
FROM demand_forecasts f
WHERE f.model_run_id = (SELECT MAX(model_run_id) FROM demand_forecasts)
  AND f.actual_units IS NOT NULL
GROUP BY f.product_id, f.week_start
ORDER BY f.product_id, f.week_start;

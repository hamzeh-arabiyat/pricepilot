SELECT f.product_id, f.region_id, f.week_start, f.forecast_units
FROM demand_forecasts f
WHERE f.model_run_id = (SELECT MAX(model_run_id) FROM demand_forecasts)
  AND f.actual_units IS NULL
ORDER BY f.product_id, f.region_id, f.week_start;

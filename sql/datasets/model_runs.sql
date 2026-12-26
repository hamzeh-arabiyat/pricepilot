SELECT model_run_id, model_type, model_name, trained_through, is_selected, parameters, metrics,
       created_at
FROM model_runs ORDER BY model_run_id DESC;

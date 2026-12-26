SELECT workflow_run_id, workflow_name, execution_key, status, details, started_at, finished_at,
       EXTRACT(EPOCH FROM finished_at - started_at) AS seconds
FROM workflow_runs ORDER BY workflow_run_id DESC LIMIT 500;

SELECT table_name, rule, COUNT(*) AS rows_rejected, MAX(detected_at) AS last_detected
FROM data_quality_issues GROUP BY table_name, rule ORDER BY rows_rejected DESC;

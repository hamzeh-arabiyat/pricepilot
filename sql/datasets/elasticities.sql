SELECT e.*, p.sku, p.product_name, c.category_name
FROM elasticity_estimates e
JOIN products p USING (product_id)
JOIN categories c USING (category_id)
WHERE e.model_run_id = (SELECT MAX(model_run_id) FROM elasticity_estimates)
ORDER BY e.product_id;

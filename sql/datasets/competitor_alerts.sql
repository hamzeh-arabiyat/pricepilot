SELECT a.*, p.sku, p.product_name, k.competitor_name, c.category_name
FROM competitor_alerts a
JOIN products p USING (product_id)
JOIN categories c USING (category_id)
JOIN competitors k USING (competitor_id)
ORDER BY a.observed_date DESC, ABS(a.estimated_weekly_revenue_impact) DESC
LIMIT 1000;

-- Regions summed to one row per product and week, for product-level charts.
SELECT product_id, week_start, SUM(units)::int AS units, SUM(revenue) AS revenue,
       SUM(contribution) AS contribution, MAX(list_price) AS list_price,
       MAX(promo_discount_pct) AS promo_discount_pct, MAX(unit_cost) AS unit_cost,
       MAX(c.competitor_avg_price) AS competitor_avg_price,
       COUNT(*) FILTER (WHERE is_stockout) AS stockout_regions
FROM mv_product_week
LEFT JOIN v_competitor_week c USING (product_id, week_start)
GROUP BY product_id, week_start
ORDER BY product_id, week_start;

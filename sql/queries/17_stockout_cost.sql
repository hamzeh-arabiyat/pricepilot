-- question: Roughly how much contribution are stockouts costing us, and where?
-- demonstrates: lost-sales estimate = each product-region's own in-stock run rate minus sales
WITH in_stock_rate AS (
    SELECT product_id, region_id,
           AVG(units) FILTER (WHERE NOT is_stockout) AS normal_units,
           SUM(contribution) / NULLIF(SUM(units), 0) AS contribution_per_unit
    FROM mv_product_week, v_business_date b
    WHERE week_start > b.last_week - 364
    GROUP BY product_id, region_id
)
SELECT c.category_name,
       COUNT(*) AS stockout_product_weeks,
       SUM(GREATEST(normal_units - units, 0)) AS estimated_lost_units,
       SUM(GREATEST(normal_units - units, 0) * contribution_per_unit)
           AS estimated_lost_contribution
FROM mv_product_week w
JOIN in_stock_rate USING (product_id, region_id)
JOIN products p USING (product_id)
JOIN categories c USING (category_id)
CROSS JOIN v_business_date b
WHERE w.is_stockout AND w.week_start > b.last_week - 364
GROUP BY c.category_name
ORDER BY estimated_lost_contribution DESC;

-- question: Which products tie up cash or keep running out, by turnover and weeks of supply?
-- demonstrates: average-balance denominator, stockout frequency, cost valuation
-- definition: turnover = COGS of the past year / average weekly inventory at cost;
--   products on sale for less than a year are scaled up to a full year
WITH yearly AS (
    SELECT w.product_id,
           SUM(cogs) * 52 / COUNT(DISTINCT week_start) AS cogs,
           SUM(on_hand_end * unit_cost) / COUNT(DISTINCT week_start) AS avg_inventory_value,
           AVG(is_stockout::int) AS stockout_rate
    FROM mv_product_week w, v_business_date b
    WHERE week_start > b.last_week - 364
    GROUP BY w.product_id
),
regional AS (  -- a company total can hide an empty region
    SELECT w.product_id,
           COUNT(*) FILTER (WHERE closing < s.lead_time_weeks * weekly) AS regions_at_risk,
           COUNT(*) FILTER (WHERE closing = 0) AS regions_empty
    FROM (
        SELECT product_id, region_id, AVG(units) AS weekly,
               MAX(on_hand_end) FILTER (WHERE week_start = b.last_week) AS closing
        FROM mv_product_week, v_business_date b
        WHERE week_start > b.last_week - 91
        GROUP BY product_id, region_id
    ) w
    JOIN v_product_snapshot s USING (product_id)
    GROUP BY w.product_id
)
SELECT s.product_id, s.sku, s.product_name, s.category_name, s.on_hand, s.on_order,
       s.weeks_of_supply, y.avg_inventory_value,
       y.cogs / NULLIF(y.avg_inventory_value, 0) AS inventory_turnover,
       y.stockout_rate, g.regions_at_risk, g.regions_empty,
       CASE WHEN s.weeks_of_supply > 26 THEN 'Excess'
            WHEN s.weeks_of_supply < s.lead_time_weeks THEN 'At risk'
            ELSE 'Healthy' END AS inventory_status
FROM v_product_snapshot s
JOIN yearly y USING (product_id)
LEFT JOIN regional g USING (product_id)
WHERE s.on_hand IS NOT NULL
ORDER BY y.avg_inventory_value DESC;

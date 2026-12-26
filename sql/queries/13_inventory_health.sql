-- question: Which products tie up cash or keep running out, by turnover and weeks of supply?
-- demonstrates: average-balance denominator, stockout frequency, cost valuation
-- definition: turnover = 52-week COGS / average weekly inventory at cost
WITH yearly AS (
    SELECT w.product_id,
           SUM(cogs) AS cogs,
           SUM(on_hand_end * unit_cost) / COUNT(DISTINCT week_start) AS avg_inventory_value,
           AVG(is_stockout::int) AS stockout_rate
    FROM mv_product_week w, v_business_date b
    WHERE week_start > b.last_week - 364
    GROUP BY w.product_id
)
SELECT s.product_id, s.sku, s.product_name, s.category_name, s.on_hand, s.on_order,
       s.weeks_of_supply, y.avg_inventory_value,
       y.cogs / NULLIF(y.avg_inventory_value, 0) AS inventory_turnover,
       y.stockout_rate,
       CASE WHEN s.weeks_of_supply > 26 THEN 'Excess'
            WHEN s.weeks_of_supply < s.lead_time_weeks THEN 'At risk'
            ELSE 'Healthy' END AS inventory_status
FROM v_product_snapshot s JOIN yearly y USING (product_id)
ORDER BY y.avg_inventory_value DESC;

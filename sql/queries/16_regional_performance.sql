-- question: How do regions differ in growth, margin and availability?
-- demonstrates: conditional aggregation with a year-over-year base
SELECT r.region_name,
       SUM(revenue) FILTER (WHERE week_start > b.last_week - 91) AS revenue,
       SUM(contribution) FILTER (WHERE week_start > b.last_week - 91) AS contribution,
       SUM(gross_profit) FILTER (WHERE week_start > b.last_week - 91)
           / SUM(revenue) FILTER (WHERE week_start > b.last_week - 91) AS gross_margin_pct,
       SUM(revenue) FILTER (WHERE week_start > b.last_week - 91)
           / NULLIF(SUM(revenue) FILTER (
               WHERE week_start BETWEEN b.last_week - 448 AND b.last_week - 364), 0) - 1
           AS revenue_yoy,
       AVG(is_stockout::int) FILTER (WHERE week_start > b.last_week - 91) AS stockout_rate
FROM mv_product_week
JOIN regions r USING (region_id)
CROSS JOIN v_business_date b
GROUP BY r.region_name
ORDER BY revenue DESC;

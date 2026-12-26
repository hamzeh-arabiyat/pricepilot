-- question: How did the last 13 weeks compare with the same 13 weeks a year ago, and the 13 before?
-- demonstrates: conditional aggregation, period-over-period comparison without double counting
-- note: AOV divides by distinct orders, so it is computed from orders and not from product rows.
WITH periods AS (
    SELECT 'current' AS period, last_week - 84 AS first_week, last_week FROM v_business_date
    UNION ALL
    SELECT 'prior_quarter', last_week - 175, last_week - 91 FROM v_business_date
    UNION ALL
    SELECT 'prior_year', last_week - 84 - 364, last_week - 364 FROM v_business_date
),
sales AS (
    SELECT period,
           SUM(units) AS units, SUM(revenue) AS revenue, SUM(list_revenue) AS list_revenue,
           SUM(cogs) AS cogs, SUM(gross_profit) AS gross_profit,
           SUM(contribution) AS contribution,
           AVG(is_stockout::int) AS stockout_rate
    FROM periods JOIN mv_product_week w ON w.week_start BETWEEN first_week AND last_week
    GROUP BY period
),
orders AS (
    SELECT period, COUNT(*) AS orders
    FROM periods
    JOIN transactions t ON t.transaction_date BETWEEN first_week AND last_week + 6
    GROUP BY period
)
SELECT period, units, revenue, list_revenue, cogs, gross_profit, contribution, stockout_rate,
       orders,
       gross_profit / NULLIF(revenue, 0) AS gross_margin_pct,
       contribution / NULLIF(revenue, 0) AS contribution_margin_pct,
       revenue / NULLIF(units, 0) AS avg_selling_price,
       revenue / NULLIF(orders, 0) AS avg_order_value,
       revenue / NULLIF(list_revenue, 0) AS price_realization
FROM sales JOIN orders USING (period)
ORDER BY period;

-- question: How are revenue, profit and margin trending, once weekly noise is smoothed out?
-- demonstrates: CTE, rolling averages, year-over-year LAG
WITH weekly AS (
    SELECT week_start,
           SUM(units) AS units,
           SUM(revenue) AS revenue,
           SUM(gross_profit) AS gross_profit,
           SUM(contribution) AS contribution
    FROM mv_product_week
    GROUP BY week_start
)
SELECT week_start, units, revenue, gross_profit, contribution,
       gross_profit / NULLIF(revenue, 0) AS gross_margin_pct,
       AVG(revenue) OVER last4 AS revenue_4w_avg,
       AVG(gross_profit) OVER last4 AS gross_profit_4w_avg,
       revenue / NULLIF(LAG(revenue, 52) OVER (ORDER BY week_start), 0) - 1 AS revenue_yoy
FROM weekly
WINDOW last4 AS (ORDER BY week_start ROWS BETWEEN 3 PRECEDING AND CURRENT ROW)
ORDER BY week_start;

-- question: Which categories make the money, and are their margins moving?
-- demonstrates: FILTER aggregation, share-of-total window, margins as ratios of sums
SELECT c.category_name,
       SUM(units) FILTER (WHERE week_start > b.last_week - 91) AS units,
       SUM(revenue) FILTER (WHERE week_start > b.last_week - 91) AS revenue,
       SUM(gross_profit) FILTER (WHERE week_start > b.last_week - 91) AS gross_profit,
       SUM(contribution) FILTER (WHERE week_start > b.last_week - 91) AS contribution,
       SUM(gross_profit) FILTER (WHERE week_start > b.last_week - 91)
           / NULLIF(SUM(revenue) FILTER (WHERE week_start > b.last_week - 91), 0)
           AS gross_margin_pct,
       SUM(gross_profit) FILTER (WHERE week_start BETWEEN b.last_week - 448 AND b.last_week - 364)
           / NULLIF(SUM(revenue) FILTER (
               WHERE week_start BETWEEN b.last_week - 448 AND b.last_week - 364), 0)
           AS gross_margin_pct_prior_year,
       SUM(revenue) FILTER (WHERE week_start > b.last_week - 91)
           / NULLIF(SUM(revenue) FILTER (
               WHERE week_start BETWEEN b.last_week - 448 AND b.last_week - 364), 0) - 1
           AS revenue_yoy,
       SUM(contribution) FILTER (WHERE week_start > b.last_week - 91)
           / SUM(SUM(contribution) FILTER (WHERE week_start > b.last_week - 91)) OVER ()
           AS contribution_share
FROM mv_product_week w
CROSS JOIN v_business_date b
JOIN products p USING (product_id)
JOIN categories c USING (category_id)
GROUP BY c.category_name
ORDER BY contribution DESC;

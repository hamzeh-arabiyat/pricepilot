-- question: Why did gross margin move between the last four weeks and the four before?
-- demonstrates: exact decomposition into price, cost and mix (percentage points)
-- method: with revenue shares w and margins m = 1 - c/p,
--   price = w1 * (c0/p0 - c0/p1),  cost = w1 * (c0 - c1)/p1,  mix = (w1 - w0) * (m0 - M0)
WITH sales AS (
    SELECT product_id,
           SUM(revenue) FILTER (WHERE week_start > b.last_week - 28) AS r1,
           SUM(units) FILTER (WHERE week_start > b.last_week - 28) AS q1,
           SUM(cogs) FILTER (WHERE week_start > b.last_week - 28) AS k1,
           SUM(revenue) FILTER (WHERE week_start <= b.last_week - 28) AS r0,
           SUM(units) FILTER (WHERE week_start <= b.last_week - 28) AS q0,
           SUM(cogs) FILTER (WHERE week_start <= b.last_week - 28) AS k0
    FROM mv_product_week, v_business_date b
    WHERE week_start > b.last_week - 56
    GROUP BY product_id
),
rates AS (
    SELECT product_id,
           COALESCE(r1, 0) / SUM(r1) OVER () AS w1,
           COALESCE(r0, 0) / SUM(r0) OVER () AS w0,
           COALESCE(r1 / NULLIF(q1, 0), r0 / NULLIF(q0, 0)) AS p1,
           COALESCE(k1 / NULLIF(q1, 0), k0 / NULLIF(q0, 0)) AS c1,
           COALESCE(r0 / NULLIF(q0, 0), r1 / NULLIF(q1, 0)) AS p0,
           COALESCE(k0 / NULLIF(q0, 0), k1 / NULLIF(q1, 0)) AS c0,
           (SUM(r0) OVER () - SUM(k0) OVER ()) / SUM(r0) OVER () AS margin0,
           (SUM(r1) OVER () - SUM(k1) OVER ()) / SUM(r1) OVER () AS margin1
    FROM sales
    WHERE COALESCE(q0, 0) + COALESCE(q1, 0) > 0
)
SELECT c.category_name,
       100 * SUM(w1 * (c0 / p0 - c0 / p1)) AS price_effect_pp,
       100 * SUM(w1 * (c0 - c1) / p1) AS cost_effect_pp,
       100 * SUM((w1 - w0) * ((1 - c0 / p0) - margin0)) AS mix_effect_pp,
       100 * MAX(margin0) AS total_margin_prior_pct,
       100 * MAX(margin1) AS total_margin_current_pct
FROM rates
JOIN products USING (product_id)
JOIN categories c USING (category_id)
GROUP BY c.category_name
ORDER BY c.category_name;

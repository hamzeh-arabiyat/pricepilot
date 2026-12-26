-- question: Do promotions create enough extra volume to pay for the discount?
-- demonstrates: event-study baseline from the non-promo weeks within five weeks
-- caution: a descriptive uplift, not a causal one. Campaigns are timed to seasonal peaks.
WITH product_week AS MATERIALIZED (
    SELECT product_id, week_start, SUM(units) AS units, SUM(contribution) AS contribution,
           MAX(promo_discount_pct) AS discount
    FROM mv_product_week GROUP BY product_id, week_start
),
promo_weeks AS (
    SELECT pr.promotion_id, pr.promotion_name, w.product_id, w.week_start, w.units,
           w.contribution, w.discount
    FROM promotions pr
    JOIN promotion_products pp USING (promotion_id)
    JOIN product_week w
      ON w.product_id = pp.product_id AND w.week_start BETWEEN pr.start_date AND pr.end_date
),
with_baseline AS (
    SELECT pw.promotion_id, pw.promotion_name, pw.product_id, pw.units, pw.contribution,
           pw.discount, AVG(b.units) AS base_units, AVG(b.contribution) AS base_contribution
    FROM promo_weeks pw
    JOIN product_week b
      ON b.product_id = pw.product_id AND b.discount = 0
     AND b.week_start BETWEEN pw.week_start - 35 AND pw.week_start + 35
    GROUP BY pw.promotion_id, pw.promotion_name, pw.product_id, pw.week_start, pw.units,
             pw.contribution, pw.discount
)
SELECT promotion_name,
       COUNT(DISTINCT product_id) AS products,
       AVG(discount) AS avg_discount_pct,
       SUM(units) / NULLIF(SUM(base_units), 0) - 1 AS unit_uplift_pct,
       SUM(contribution) - SUM(base_contribution) AS incremental_contribution
FROM with_baseline
GROUP BY promotion_id, promotion_name
ORDER BY incremental_contribution DESC;

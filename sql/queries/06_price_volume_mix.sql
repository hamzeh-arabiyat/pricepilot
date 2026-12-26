-- question: Did revenue change versus last year because of price, volume, mix or new products?
-- demonstrates: revenue decomposition with a FULL JOIN; the five effects sum to the change
-- method: over products sold in both periods,
--   price  = SUM((P1 - P0) * Q1)
--   volume = (sum Q1 - sum Q0) * average P0
--   mix    = SUM((Q1 - Q0 * sum Q1 / sum Q0) * P0)
WITH base AS (
    SELECT product_id,
           SUM(units) AS q, SUM(revenue) AS r
    FROM mv_product_week, v_business_date b
    WHERE week_start BETWEEN b.last_week - 448 AND b.last_week - 364
    GROUP BY product_id HAVING SUM(units) > 0
),
current_period AS (
    SELECT product_id,
           SUM(units) AS q, SUM(revenue) AS r
    FROM mv_product_week, v_business_date b
    WHERE week_start > b.last_week - 91
    GROUP BY product_id HAVING SUM(units) > 0
),
joined AS (
    SELECT p.category_id,
           base.q AS q0, base.r AS r0, base.r / base.q AS p0,
           cur.q AS q1, cur.r AS r1, cur.r / cur.q AS p1
    FROM base
    FULL JOIN current_period cur USING (product_id)
    JOIN products p USING (product_id)
),
totals AS (
    SELECT category_id,
           SUM(q0) FILTER (WHERE q1 IS NOT NULL) AS q0_total,
           SUM(q1) FILTER (WHERE q0 IS NOT NULL) AS q1_total,
           SUM(r0) FILTER (WHERE q1 IS NOT NULL) AS r0_total
    FROM joined GROUP BY category_id
)
SELECT c.category_name,
       COALESCE(SUM(r0), 0) AS revenue_prior,
       COALESCE(SUM(r1), 0) AS revenue_current,
       COALESCE(SUM((p1 - p0) * q1), 0) AS price_effect,
       MAX((q1_total - q0_total) * r0_total / q0_total) AS volume_effect,
       COALESCE(SUM((q1 - q0 * q1_total / q0_total) * p0), 0) AS mix_effect,
       COALESCE(SUM(r1) FILTER (WHERE q0 IS NULL), 0) AS new_product_effect,
       -COALESCE(SUM(r0) FILTER (WHERE q1 IS NULL), 0) AS discontinued_effect
FROM joined
JOIN totals USING (category_id)
JOIN categories c USING (category_id)
GROUP BY c.category_name
ORDER BY revenue_current DESC;

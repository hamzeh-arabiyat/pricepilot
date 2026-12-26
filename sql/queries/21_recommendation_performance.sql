-- question: Did approved price changes earn what was projected?
-- demonstrates: difference-in-differences against products of the same category that were held
-- method: contribution per week in the four full weeks from the effective date, less the four
--   weeks before, less the average relative change of held products in the category.
-- typical_noise: how far the contribution of held products in the category strayed from their
--   average change, applied to this product. A gain below twice this size may be chance.
-- caution: descriptive for one product. Judge the total over many changes. Products were not
--   chosen at random, so only a randomized test proves cause.
WITH applied AS (
    SELECT r.recommendation_id, r.product_id, p.category_id, r.batch_key, r.approved_price,
           r.current_price, r.profit_impact AS projected_gain,
           (date_trunc('week', r.effective_date + 6))::date AS first_week
    FROM pricing_recommendations r JOIN products p USING (product_id)
    WHERE r.status = 'approved' AND r.effective_date IS NOT NULL
),
measurable AS (
    SELECT a.* FROM applied a, v_business_date b WHERE a.first_week + 21 <= b.last_week
),
weekly AS (
    SELECT product_id, week_start, SUM(contribution) AS contribution, MAX(list_price) AS price
    FROM mv_product_week GROUP BY product_id, week_start
),
own AS (
    SELECT m.recommendation_id,
           SUM(w.contribution) FILTER (WHERE w.week_start < m.first_week) AS before,
           SUM(w.contribution) FILTER (WHERE w.week_start >= m.first_week) AS after,
           MAX(w.price) FILTER (WHERE w.week_start = m.first_week) AS price_charged
    FROM measurable m
    JOIN weekly w ON w.product_id = m.product_id
     AND w.week_start BETWEEN m.first_week - 28 AND m.first_week + 21
    GROUP BY m.recommendation_id
),
held_product AS (
    SELECT m.recommendation_id, h.product_id,
           COALESCE(SUM(w.contribution) FILTER (WHERE w.week_start < m.first_week), 0) AS before,
           COALESCE(SUM(w.contribution) FILTER (WHERE w.week_start >= m.first_week), 0) AS after
    FROM measurable m
    JOIN pricing_recommendations h
      ON h.batch_key = m.batch_key AND h.status IN ('no_action', 'rejected')
    JOIN products hp ON hp.product_id = h.product_id AND hp.category_id = m.category_id
    JOIN weekly w ON w.product_id = h.product_id
     AND w.week_start BETWEEN m.first_week - 28 AND m.first_week + 21
    GROUP BY m.recommendation_id, h.product_id
),
held AS (
    SELECT recommendation_id, SUM(after) / NULLIF(SUM(before), 0) - 1 AS drift,
           -- variance of the relative change, weighted by contribution before the change
           SUM(after * after / before) FILTER (WHERE before > 0)
               / SUM(before) FILTER (WHERE before > 0)
             - POWER(SUM(after) FILTER (WHERE before > 0)
               / SUM(before) FILTER (WHERE before > 0), 2) AS variance
    FROM held_product GROUP BY recommendation_id
)
SELECT p.sku, p.product_name, c.category_name, m.first_week, m.current_price, m.approved_price,
       o.price_charged, m.projected_gain, o.before AS contribution_before,
       o.after AS contribution_after, COALESCE(h.drift, 0) AS held_products_change,
       o.after - o.before * (1 + COALESCE(h.drift, 0)) AS measured_gain,
       ABS(o.before) * SQRT(GREATEST(h.variance, 0)) AS typical_noise
FROM measurable m
JOIN own o USING (recommendation_id)
LEFT JOIN held h USING (recommendation_id)
JOIN products p USING (product_id)
JOIN categories c ON c.category_id = p.category_id
ORDER BY m.projected_gain DESC;

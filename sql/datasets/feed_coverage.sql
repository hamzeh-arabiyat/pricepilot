-- Share of expected competitor quotes received each week (expected = pairs ever observed).
WITH pairs AS (
    SELECT competitor_id, COUNT(DISTINCT product_id) AS carried
    FROM competitor_prices GROUP BY competitor_id
)
SELECT k.competitor_name, cp.observed_date AS week_start,
       COUNT(*)::float / MAX(pairs.carried) AS coverage
FROM competitor_prices cp
JOIN pairs USING (competitor_id)
JOIN competitors k USING (competitor_id)
GROUP BY k.competitor_name, cp.observed_date
ORDER BY 1, 2;

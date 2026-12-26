-- Weekly competitor average and our price index. Index 100 = parity, above 100 = we cost more.
-- net_price_index compares what shoppers see: our price after promotions.
-- A missing quote is replaced by that rival's last one, up to four weeks old. Otherwise the
-- average would move whenever a cheap rival's quote is missing, with no price changed.
CREATE VIEW v_competitor_week AS
WITH pairs AS (
    SELECT competitor_id, product_id, MIN(observed_date) AS first_seen
    FROM competitor_prices GROUP BY competitor_id, product_id
),
grid AS (
    SELECT k.competitor_id, pp.product_id, pp.week_start, cp.price,
           COUNT(cp.price) OVER (
               PARTITION BY k.competitor_id, pp.product_id ORDER BY pp.week_start
           ) AS quote_number
    FROM pairs k
    JOIN product_prices pp ON pp.product_id = k.product_id AND pp.week_start >= k.first_seen
    LEFT JOIN competitor_prices cp
      ON cp.competitor_id = k.competitor_id AND cp.product_id = pp.product_id
     AND cp.observed_date = pp.week_start
),
filled AS (
    SELECT product_id, week_start,
           FIRST_VALUE(price) OVER quote AS price,
           week_start - FIRST_VALUE(week_start) OVER quote AS age_days
    FROM grid
    WHERE quote_number > 0
    WINDOW quote AS (PARTITION BY competitor_id, product_id, quote_number ORDER BY week_start)
)
SELECT f.product_id,
       f.week_start,
       AVG(f.price)::numeric(12, 2) AS competitor_avg_price,
       MIN(f.price) AS competitor_min_price,
       COUNT(*) AS competitors_observed,
       pp.list_price * (1 - pp.promo_discount_pct) AS our_net_price,
       100 * pp.list_price * (1 - pp.promo_discount_pct) / AVG(f.price) AS net_price_index
FROM filled f
JOIN product_prices pp USING (product_id, week_start)
WHERE f.age_days <= 28
GROUP BY f.product_id, f.week_start, pp.list_price, pp.promo_discount_pct;

-- Weekly competitor average and our price index. Index 100 = parity, above 100 = we cost more.
CREATE VIEW v_competitor_week AS
SELECT cp.product_id,
       cp.observed_date AS week_start,
       AVG(cp.price)::numeric(12, 2) AS competitor_avg_price,
       MIN(cp.price) AS competitor_min_price,
       COUNT(*) AS competitors_observed,
       pp.list_price * (1 - pp.promo_discount_pct) AS our_net_price,
       100 * pp.list_price * (1 - pp.promo_discount_pct) / AVG(cp.price) AS price_index
FROM competitor_prices cp
JOIN product_prices pp
  ON pp.product_id = cp.product_id AND pp.week_start = cp.observed_date
GROUP BY cp.product_id, cp.observed_date, pp.list_price, pp.promo_discount_pct;

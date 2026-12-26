-- question: Which competitor price changes this week are large enough to need a response?
-- demonstrates: LAG over an irregular series (missing observations are skipped, not zero-filled)
WITH moves AS (
    SELECT competitor_id, product_id, observed_date, price,
           LAG(price) OVER w AS previous_price,
           LAG(observed_date) OVER w AS previous_date
    FROM competitor_prices
    WHERE observed_date >= (SELECT MAX(observed_date) - 42 FROM competitor_prices)
    WINDOW w AS (PARTITION BY competitor_id, product_id ORDER BY observed_date)
)
SELECT m.product_id, s.sku, s.product_name, s.category_name, m.competitor_id, k.competitor_name,
       m.observed_date, m.previous_date, m.previous_price, m.price AS new_price,
       m.price / m.previous_price - 1 AS change_pct,
       s.list_price AS our_price, s.competitor_count, s.revenue_13w / 13 AS weekly_revenue
FROM moves m
JOIN v_product_snapshot s USING (product_id)
JOIN competitors k USING (competitor_id)
WHERE m.observed_date = (SELECT MAX(observed_date) FROM competitor_prices)
  AND ABS(m.price / m.previous_price - 1) >= 0.05
ORDER BY s.revenue_13w * ABS(m.price / m.previous_price - 1) DESC;

-- Lowest and highest price customers actually faced in the past year.
SELECT product_id,
       MIN(list_price * (1 - promo_discount_pct)) AS min_observed_price,
       MAX(list_price) AS max_observed_price
FROM product_prices, v_business_date b
WHERE week_start > b.last_week - 364
GROUP BY product_id;

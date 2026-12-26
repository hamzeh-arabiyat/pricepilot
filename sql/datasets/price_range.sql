-- Lowest and highest price customers actually faced in the past year, with the usual margin on
-- list price and the usual unit cost (medians over the year).
SELECT product_id,
       MIN(list_price * (1 - promo_discount_pct)) AS min_observed_price,
       MAX(list_price) AS max_observed_price,
       PERCENTILE_CONT(0.5) WITHIN GROUP (ORDER BY (1 - unit_cost / list_price)::float)
           AS usual_margin,
       PERCENTILE_CONT(0.5) WITHIN GROUP (ORDER BY unit_cost::float) AS usual_cost
FROM product_prices, v_business_date b
WHERE week_start > b.last_week - 364
GROUP BY product_id;

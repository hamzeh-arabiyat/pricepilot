-- The reporting clock: the last full week of sales history. Never CURRENT_DATE, so results
-- are reproducible whenever the project is run.
CREATE VIEW v_business_date AS
SELECT MAX(week_start) AS last_week,
       (MAX(week_start) + 7) AS as_of_date
FROM product_prices;

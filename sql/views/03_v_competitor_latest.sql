-- Latest price per competitor and product, ignoring quotes older than four weeks.
CREATE VIEW v_competitor_latest AS
WITH ranked AS (
    SELECT cp.*,
           ROW_NUMBER() OVER (
               PARTITION BY competitor_id, product_id ORDER BY observed_date DESC
           ) AS rn
    FROM competitor_prices cp
    WHERE observed_date > (SELECT MAX(observed_date) - 28 FROM competitor_prices)
)
SELECT competitor_id, product_id, observed_date, price
FROM ranked
WHERE rn = 1;

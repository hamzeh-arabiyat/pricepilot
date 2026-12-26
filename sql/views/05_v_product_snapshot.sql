-- Current state of each product: the single input row used by the pricing engine.
-- price_realization = invoiced revenue / list revenue over 13 weeks, excluding promo weeks,
-- so a temporary promotion does not look like permanent customer discounting.
-- lowest_realization = the same share for customers on the deepest regular discount.
-- cost_at_last_price = unit cost in the week the present list price took effect.
-- Competitor prices are each rival's median quote of the last four weeks, so that a short
-- campaign does not trigger a price change. list_price_index compares regular prices,
-- net_price_index compares what shoppers pay this week.
CREATE VIEW v_product_snapshot AS
WITH recent AS (
    SELECT product_id,
           SUM(units) AS units_13w,
           SUM(revenue) AS revenue_13w,
           SUM(gross_profit) AS gross_profit_13w,
           SUM(contribution) AS contribution_13w,
           SUM(revenue) FILTER (WHERE promo_discount_pct = 0)
               / NULLIF(SUM(list_revenue) FILTER (WHERE promo_discount_pct = 0), 0)
               AS price_realization,
           AVG(is_stockout::int) AS stockout_rate_13w
    FROM mv_product_week, v_business_date b
    WHERE week_start > b.last_week - 91
    GROUP BY product_id
),
stock AS (
    SELECT product_id,
           SUM(on_hand_end) AS on_hand,
           SUM(on_order) AS on_order
    FROM inventory_snapshots, v_business_date b
    WHERE week_start = b.last_week
    GROUP BY product_id
),
typical_quote AS (
    SELECT product_id, competitor_id, MAX(observed_date) AS last_seen,
           PERCENTILE_CONT(0.5) WITHIN GROUP (ORDER BY price) AS price
    FROM competitor_prices
    WHERE observed_date > (SELECT MAX(observed_date) - 28 FROM competitor_prices)
    GROUP BY product_id, competitor_id
),
competition AS (
    SELECT product_id,
           AVG(price) AS competitor_avg_price,
           MIN(price) AS competitor_min_price,
           COUNT(*) AS competitor_count,
           MAX(last_seen) AS competitor_last_seen
    FROM typical_quote
    GROUP BY product_id
),
discounts AS (
    SELECT ti.product_id,
           PERCENTILE_CONT(0.05) WITHIN GROUP (ORDER BY (1 - ti.customer_discount_pct)::float)
               AS lowest_realization
    FROM transaction_items ti
    JOIN transactions t USING (transaction_id)
    CROSS JOIN v_business_date b
    WHERE t.transaction_date > b.last_week - 85
    GROUP BY ti.product_id
),
price_steps AS (
    SELECT product_id, week_start, unit_cost,
           list_price IS DISTINCT FROM LAG(list_price) OVER (
               PARTITION BY product_id ORDER BY week_start) AS is_new_price
    FROM product_prices
),
last_change AS (
    SELECT DISTINCT ON (product_id) product_id, unit_cost AS cost_at_last_price,
           week_start AS price_since
    FROM price_steps
    WHERE is_new_price
    ORDER BY product_id, week_start DESC
)
SELECT p.product_id, p.sku, p.product_name, p.brand_tier, p.launch_date,
       c.category_id, c.category_name, p.supplier_id, s.lead_time_weeks,
       pp.list_price, pp.promo_discount_pct, pp.unit_cost, p.variable_cost,
       p.price_floor, l.cost_at_last_price, l.price_since,
       rr.return_rate, bs.payment_fee_rate AS fee_rate,
       COALESCE(r.price_realization, 1) AS price_realization,
       COALESCE(d.lowest_realization, r.price_realization, 1)::float AS lowest_realization,
       r.units_13w, r.revenue_13w, r.gross_profit_13w, r.contribution_13w, r.stockout_rate_13w,
       k.on_hand, k.on_order,
       k.on_hand / NULLIF(r.units_13w / 13.0, 0) AS weeks_of_supply,
       m.competitor_avg_price::numeric(12, 2) AS competitor_avg_price,
       m.competitor_min_price::numeric(12, 2) AS competitor_min_price,
       COALESCE(m.competitor_count, 0) AS competitor_count,
       m.competitor_last_seen,
       (100 * pp.list_price / m.competitor_avg_price)::float AS list_price_index,
       (100 * pp.list_price * (1 - pp.promo_discount_pct) / m.competitor_avg_price)::float
           AS net_price_index
FROM products p
JOIN categories c USING (category_id)
JOIN suppliers s USING (supplier_id)
JOIN v_return_rate rr USING (product_id)
JOIN last_change l USING (product_id)
CROSS JOIN business_settings bs
CROSS JOIN v_business_date b
JOIN product_prices pp ON pp.product_id = p.product_id AND pp.week_start = b.last_week
LEFT JOIN recent r ON r.product_id = p.product_id
LEFT JOIN stock k ON k.product_id = p.product_id
LEFT JOIN discounts d ON d.product_id = p.product_id
LEFT JOIN competition m ON m.product_id = p.product_id;

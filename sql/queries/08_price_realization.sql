-- question: How much of list price do we keep after promotions and customer discounts?
-- demonstrates: price waterfall by customer tier across a four-table join
SELECT c.segment, c.discount_tier,
       COUNT(DISTINCT t.transaction_id) AS orders,
       SUM(ti.quantity * ti.list_price) AS list_revenue,
       SUM(ti.quantity * ti.list_price * ti.promo_discount_pct) AS promo_discounts,
       SUM(ti.quantity * (ti.list_price * (1 - ti.promo_discount_pct) - ti.unit_price))
           AS customer_discounts,
       SUM(ti.quantity * ti.unit_price) AS net_revenue,
       SUM(ti.quantity * ti.unit_price) / SUM(ti.quantity * ti.list_price) AS price_realization,
       1 - SUM(ti.quantity * ti.unit_cost) / SUM(ti.quantity * ti.unit_price) AS gross_margin_pct
FROM transaction_items ti
JOIN transactions t USING (transaction_id)
JOIN customers c USING (customer_id)
CROSS JOIN v_business_date b
WHERE t.transaction_date >= b.last_week - 357
GROUP BY c.segment, c.discount_tier
ORDER BY net_revenue DESC;

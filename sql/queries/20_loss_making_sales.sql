-- question: Which sales lose money once every discount and cost is counted, and why?
-- demonstrates: line-level profitability with a mutually exclusive cause
WITH lines AS (
    SELECT ti.product_id, c.segment, c.discount_tier, ti.promo_discount_pct,
           ti.quantity * ti.unit_price AS revenue,
           ti.quantity * (ti.unit_price * (1 - r.return_rate - s.payment_fee_rate)
               - ti.unit_cost * (1 - r.return_rate) - p.variable_cost * (1 + r.return_rate))
               AS contribution
    FROM transaction_items ti
    JOIN transactions t USING (transaction_id)
    JOIN customers c USING (customer_id)
    JOIN products p USING (product_id)
    JOIN v_return_rate r USING (product_id)
    CROSS JOIN business_settings s
    CROSS JOIN v_business_date b
    WHERE t.transaction_date >= b.last_week - 357
)
SELECT segment, discount_tier,
       CASE WHEN promo_discount_pct > 0 THEN 'During a promotion' ELSE 'Regular price' END
           AS sold_when,
       COUNT(*) AS order_lines,
       COUNT(*) FILTER (WHERE contribution < 0) AS losing_lines,
       SUM(revenue) FILTER (WHERE contribution < 0) AS losing_revenue,
       SUM(contribution) FILTER (WHERE contribution < 0) AS lost_contribution
FROM lines
GROUP BY 1, 2, 3
HAVING COUNT(*) FILTER (WHERE contribution < 0) > 0
ORDER BY lost_contribution;

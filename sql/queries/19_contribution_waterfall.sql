-- question: Where does each dollar of list price go, from promotions to returns?
-- demonstrates: a waterfall whose steps add up exactly to contribution
SELECT c.category_name,
       SUM(list_revenue) AS list_revenue,
       SUM(promo_revenue - list_revenue) AS promotions,
       SUM(revenue - promo_revenue) AS customer_discounts,
       -SUM(cogs) AS product_cost,
       -SUM(variable_costs) AS freight_and_handling,
       -SUM(payment_fees) AS payment_fees,
       -SUM(returns_cost) AS returns,
       SUM(contribution) AS contribution
FROM mv_product_week
CROSS JOIN v_business_date b
JOIN products p USING (product_id)
JOIN categories c USING (category_id)
WHERE week_start > b.last_week - 91
GROUP BY c.category_name
ORDER BY contribution DESC;

-- question: How concentrated is revenue, and which customers are going quiet?
-- demonstrates: RFM scoring with NTILE, recency relative to the business date
WITH activity AS (
    SELECT c.customer_id, c.segment, c.discount_tier,
           b.last_week + 6 - MAX(t.transaction_date) AS recency_days,
           COUNT(DISTINCT t.transaction_id) AS orders,
           SUM(ti.quantity * ti.unit_price) AS revenue
    FROM customers c
    JOIN transactions t USING (customer_id)
    JOIN transaction_items ti USING (transaction_id)
    CROSS JOIN v_business_date b
    GROUP BY c.customer_id, c.segment, c.discount_tier, b.last_week
),
scored AS (
    SELECT *,
           NTILE(10) OVER (PARTITION BY segment ORDER BY revenue DESC) AS revenue_decile,
           SUM(revenue) OVER (PARTITION BY segment) AS segment_revenue
    FROM activity
)
SELECT segment, revenue_decile, COUNT(*) AS customers, SUM(revenue) AS revenue,
       SUM(revenue) / MAX(segment_revenue) AS share_of_segment,
       AVG(orders) AS avg_orders, AVG(recency_days) AS avg_recency_days,
       AVG((recency_days > 90)::int) AS share_inactive_90d
FROM scored
GROUP BY segment, revenue_decile
ORDER BY segment, revenue_decile;

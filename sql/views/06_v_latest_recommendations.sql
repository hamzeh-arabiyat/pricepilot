-- The current recommendation batch, with product context and a profit rank.
CREATE VIEW v_latest_recommendations AS
WITH latest AS (
    SELECT batch_key
    FROM pricing_recommendations
    ORDER BY activated_at DESC, recommendation_id DESC
    LIMIT 1
)
SELECT r.*, p.sku, p.product_name, p.brand_tier, c.category_name,
       RANK() OVER (ORDER BY r.profit_impact DESC) AS profit_rank
FROM pricing_recommendations r
JOIN latest USING (batch_key)
JOIN products p USING (product_id)
JOIN categories c USING (category_id);

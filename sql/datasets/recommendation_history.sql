SELECT h.history_id, h.recommendation_id, p.sku, p.product_name, r.action, r.current_price,
       r.recommended_price, h.from_status, h.to_status, h.actor, h.note, h.created_at
FROM recommendation_history h
JOIN pricing_recommendations r USING (recommendation_id)
JOIN products p USING (product_id)
WHERE h.from_status IS NOT NULL
ORDER BY h.history_id DESC
LIMIT 2000;

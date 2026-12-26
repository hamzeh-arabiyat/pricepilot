# Data dictionary

In the demo all data is synthetic. Money is in US dollars or the currency of the imported data, weeks start on Monday, and percentages are stored as fractions (0.05 = 5%).

## Metric formulas

| Metric | Formula |
| --- | --- |
| Revenue | Sum of quantity x net unit price |
| Gross profit | Revenue - landed product cost |
| Gross margin | Gross profit / revenue |
| Contribution | Gross profit - variable cost (freight, picking and packing) - payment fees - cost of returns |
| Payment fees | Revenue x payment fee rate |
| Cost of returns | Return rate x (revenue - landed cost + variable cost). Goods go back to stock, and handling is paid a second time |
| Return rate | Units returned / units sold, by product. Under 50 units sold, the category rate |
| Contribution margin | Contribution / revenue |
| Average selling price | Revenue / units |
| Average order value | Revenue / orders |
| Price realization | Revenue / revenue at list price |
| Inventory turnover | Annualized cost of goods sold / average inventory at cost |
| Stockout rate | Product-region weeks ending with no stock / all product-region weeks |
| Weeks of supply | Units on hand / average weekly units over 13 weeks |
| Price index | Our price / average competitor price x 100. Above 100 means we cost more |
| Discount effectiveness | Contribution during a promotion - contribution expected from nearby normal weeks |
| Own-price elasticity | % change in units / % change in price |
| Price effect on revenue | (new price - old price) x new units |
| Volume effect on revenue | Old revenue x growth in total company units, over products sold in both periods |
| Mix effect on revenue | What is left for continuing products after price and volume |
| WAPE | Sum of absolute errors / sum of actual units |
| Forecast bias | Sum of (forecast - actual) / sum of actual units |

ABC classes: A products make up the first 80% of revenue, B the next 15% and C the last 5%.

## Views

| View | Purpose |
| --- | --- |
| `mv_product_week` | Units, revenue, cost and stock per product, region and week. Weeks without sales are included as zeros. Refreshed after loading |
| `v_business_date` | The reporting date: the last full week of data, not today's date |
| `v_return_rate` | Share of units returned per product |
| `v_competitor_latest` | Latest quote per competitor and product, ignoring quotes older than four weeks |
| `v_competitor_week` | Weekly competitor average and price index |
| `v_product_snapshot` | Current state of each product, used as optimizer input |
| `v_latest_recommendations` | The newest recommendation batch |


## Reference data

### `categories`

Ten product categories.

| Column | Type | Key | Notes |
| --- | --- | --- | --- |
| `category_id` | integer | PK |  |
| `category_code` | varchar(3) | unique |  |
| `category_name` | varchar(60) | unique |  |

### `regions`

Four US sales regions.

| Column | Type | Key | Notes |
| --- | --- | --- | --- |
| `region_id` | integer | PK |  |
| `region_name` | varchar(30) | unique |  |

### `suppliers`

Fictional suppliers.

| Column | Type | Key | Notes |
| --- | --- | --- | --- |
| `supplier_id` | integer | PK |  |
| `supplier_name` | varchar(80) | unique |  |
| `country` | varchar(2) |  |  |
| `lead_time_weeks` | integer |  | Normal weeks from order to receipt |

### `products`

One row per product.

| Column | Type | Key | Notes |
| --- | --- | --- | --- |
| `product_id` | integer | PK |  |
| `sku` | varchar(12) | unique |  |
| `product_name` | varchar(120) |  |  |
| `category_id` | integer | to `categories` |  |
| `supplier_id` | integer | to `suppliers` |  |
| `brand_tier` | varchar(10) |  | Premium, Standard or Value |
| `variable_cost` | numeric(12, 2) |  | Freight, picking and packing per unit, on top of landed cost |
| `launch_date` | date |  | First week on sale |
| `price_floor` | numeric(12, 2) |  | Lowest allowed list price, such as a minimum advertised price. May be empty |

### `customers`

Retail and wholesale customers.

| Column | Type | Key | Notes |
| --- | --- | --- | --- |
| `customer_id` | integer | PK |  |
| `customer_name` | varchar(80) |  |  |
| `segment` | varchar(10) |  | Retail or Wholesale |
| `region_id` | integer | to `regions` |  |
| `state` | varchar(2) |  |  |
| `discount_tier` | varchar(10) |  | Tier that sets the customer discount |
| `signup_date` | date |  |  |

### `competitors`

Five fictional competitors.

| Column | Type | Key | Notes |
| --- | --- | --- | --- |
| `competitor_id` | integer | PK |  |
| `competitor_name` | varchar(60) | unique |  |
| `competitor_type` | varchar(40) |  | Discounter, chain or specialist |

### `promotions`

Promotion calendar.

| Column | Type | Key | Notes |
| --- | --- | --- | --- |
| `promotion_id` | integer | PK |  |
| `promotion_name` | varchar(80) |  |  |
| `start_date` | date |  |  |
| `end_date` | date |  |  |

### `promotion_products`

Products in each promotion.

| Column | Type | Key | Notes |
| --- | --- | --- | --- |
| `promotion_id` | integer | PK, to `promotions` |  |
| `product_id` | integer | PK, to `products` |  |
| `discount_pct` | numeric(6, 4) |  | Fraction off list price |

## Weekly facts and sales

### `product_prices`

Weekly list price and cost per product.

| Column | Type | Key | Notes |
| --- | --- | --- | --- |
| `product_id` | integer | PK, to `products` |  |
| `week_start` | date | PK | Monday of the week |
| `list_price` | numeric(12, 2) |  | Price before any discount |
| `promo_discount_pct` | numeric(6, 4) |  | Promotion depth that week |
| `unit_cost` | numeric(12, 2) |  | Landed cost per unit |

### `competitor_prices`

Weekly competitor quotes. Some are missing on purpose.

| Column | Type | Key | Notes |
| --- | --- | --- | --- |
| `competitor_id` | integer | PK, to `competitors` |  |
| `product_id` | integer | PK, to `products` |  |
| `observed_date` | date | PK |  |
| `price` | numeric(12, 2) |  | Observed selling price |

### `returns`

Units sent back by customers.

| Column | Type | Key | Notes |
| --- | --- | --- | --- |
| `product_id` | integer | PK |  |
| `week_start` | date | PK |  |
| `quantity` | integer |  | Units returned |

### `inventory_snapshots`

Weekly stock per product and region.

| Column | Type | Key | Notes |
| --- | --- | --- | --- |
| `product_id` | integer | PK, to `products` |  |
| `region_id` | integer | PK, to `regions` |  |
| `week_start` | date | PK |  |
| `on_hand_start` | integer |  | Available to sell this week, after receipts |
| `units_received` | integer |  | Arrived this week |
| `on_hand_end` | integer |  | Zero means the product ran out: demand is censored |
| `on_order` | integer |  | Ordered but not yet received |

### `transactions`

Order headers.

| Column | Type | Key | Notes |
| --- | --- | --- | --- |
| `transaction_id` | bigint | PK |  |
| `customer_id` | integer | to `customers` |  |
| `transaction_date` | date |  |  |

### `transaction_items`

Order lines.

| Column | Type | Key | Notes |
| --- | --- | --- | --- |
| `line_id` | bigint | PK |  |
| `transaction_id` | bigint | to `transactions` |  |
| `product_id` | integer | to `products` |  |
| `quantity` | integer |  |  |
| `list_price` | numeric(12, 2) |  | List price at time of sale |
| `promo_discount_pct` | numeric(6, 4) |  | Promotion depth applied |
| `customer_discount_pct` | numeric(6, 4) |  | Customer discount applied |
| `unit_price` | numeric(12, 2) |  | Net price actually invoiced |
| `unit_cost` | numeric(12, 2) |  | Landed cost at time of sale |

## Models and results

### `model_runs`

One row per trained model or simulation.

| Column | Type | Key | Notes |
| --- | --- | --- | --- |
| `model_run_id` | integer | PK |  |
| `model_type` | varchar(20) |  |  |
| `model_name` | varchar(60) |  |  |
| `trained_through` | date |  | Last week of data the run used |
| `is_selected` | boolean |  | Chosen for production |
| `parameters` | jsonb |  | Settings as JSON |
| `metrics` | jsonb |  | Results as JSON |
| `artifact_path` | text |  | Saved model file. May be empty |
| `created_at` | datetime |  |  |

### `elasticity_estimates`

Price elasticity per product and run.

| Column | Type | Key | Notes |
| --- | --- | --- | --- |
| `model_run_id` | integer | PK, to `model_runs` |  |
| `product_id` | integer | PK, to `products` |  |
| `raw_elasticity` | double |  | Estimate from the product's own data only. May be empty |
| `raw_std_error` | double |  | May be empty |
| `category_elasticity` | double |  | Category mean it is pulled towards |
| `elasticity` | double |  | Shrunk estimate used for pricing |
| `std_error` | double |  |  |
| `ci_low` | double |  | Lower 95% limit |
| `ci_high` | double |  | Upper 95% limit |
| `cross_elasticity` | double |  | Response to competitor price |
| `weight_on_product` | double |  | Weight on own data, 0 to 1 |
| `price_variation` | double |  | Standard deviation of log price |
| `observations` | integer |  | Usable product-region-weeks |
| `reliability` | varchar(10) |  | high, medium or low |
| `source` | varchar(20) |  | category or blended |

### `demand_forecasts`

Forecasts for the next four weeks and the hold-out period.

| Column | Type | Key | Notes |
| --- | --- | --- | --- |
| `model_run_id` | integer | PK, to `model_runs` |  |
| `product_id` | integer | PK, to `products` |  |
| `region_id` | integer | PK, to `regions` |  |
| `week_start` | date | PK |  |
| `forecast_units` | double |  | Expected units at today's price |
| `actual_units` | integer |  | Filled for the hold-out period only. May be empty |
| `is_stockout` | boolean |  | Filled for the hold-out period only. May be empty |

### `strategy_results`

Backtest totals per scenario, strategy and seed.

| Column | Type | Key | Notes |
| --- | --- | --- | --- |
| `model_run_id` | integer | PK, to `model_runs` |  |
| `scenario` | varchar(40) | PK |  |
| `strategy` | varchar(40) | PK |  |
| `seed` | integer | PK |  |
| `revenue` | double |  |  |
| `contribution` | double |  |  |
| `gross_profit` | double |  |  |
| `units` | double |  |  |
| `stockout_rate` | double |  |  |
| `inventory_utilization` | double |  | Units sold as a share of units available |

## Decisions and operations

### `pricing_recommendations`

Recommendations and their status.

| Column | Type | Key | Notes |
| --- | --- | --- | --- |
| `recommendation_id` | integer | PK |  |
| `batch_key` | varchar(64) |  | Identifies one generation request; makes regeneration idempotent |
| `product_id` | integer | to `products` |  |
| `as_of_date` | date |  | Decision date |
| `objective` | varchar(20) |  | Policy objective used |
| `current_price` | numeric(12, 2) |  |  |
| `recommended_price` | numeric(12, 2) |  |  |
| `price_change_pct` | double |  | Fraction, 0.05 = 5% |
| `unit_cost` | numeric(12, 2) |  |  |
| `variable_cost` | numeric(12, 2) |  |  |
| `price_realization` | double |  | Net price as a share of list price |
| `current_margin_pct` | double |  | Contribution margin today |
| `projected_margin_pct` | double |  | Contribution margin at the new price |
| `competitor_avg_price` | numeric(12, 2) |  | May be empty |
| `elasticity` | double |  |  |
| `elasticity_ci_low` | double |  |  |
| `elasticity_ci_high` | double |  |  |
| `current_demand` | double |  | Units over the horizon at the current price |
| `projected_demand` | double |  | Units over the horizon at the new price |
| `revenue_impact` | double |  |  |
| `profit_impact` | double |  | Change in contribution over the horizon |
| `profit_impact_low` | double |  | 5th percentile |
| `profit_impact_high` | double |  | 95th percentile |
| `probability_of_gain` | double |  | Share of draws in which contribution rises |
| `confidence` | varchar(10) |  | high, medium or low |
| `risk` | varchar(10) |  | high, medium or low |
| `action` | varchar(15) |  | increase, decrease, maintain or manual_review |
| `rationale` | text |  | Sentence shown to users |
| `binding_constraints` | jsonb |  | Limits that stopped the price moving further |
| `status` | varchar(12) |  | pending, approved, rejected, superseded or no_action |
| `created_at` | datetime |  |  |
| `basis` | varchar(20) |  | optimized, or pass_through for a cost increase passed on |
| `current_revenue` | double |  | Expected over the horizon at the current price |
| `current_profit` | double |  | Expected contribution over the horizon at the current price |
| `breakeven_elasticity` | double |  | The change loses money if customers are more price sensitive than this. May be empty |
| `failure_conditions` | text |  | When the advice would be wrong |
| `approved_price` | numeric(12, 2) |  | Price decided by the approver, which may differ from the recommended one. May be empty |
| `effective_date` | date |  | First day of the approved price. May be empty |
| `activated_at` | datetime |  | When this batch became the current one |

### `recommendation_history`

Append-only audit trail. A trigger blocks updates and deletes.

| Column | Type | Key | Notes |
| --- | --- | --- | --- |
| `history_id` | integer | PK |  |
| `recommendation_id` | integer | to `pricing_recommendations` |  |
| `from_status` | varchar(12) |  | May be empty |
| `to_status` | varchar(12) |  |  |
| `actor` | varchar(80) |  | Who made the decision |
| `note` | text |  | Reason given. May be empty |
| `created_at` | datetime |  |  |

### `competitor_alerts`

Notable competitor price moves.

| Column | Type | Key | Notes |
| --- | --- | --- | --- |
| `alert_id` | integer | PK |  |
| `product_id` | integer | to `products` |  |
| `competitor_id` | integer | to `competitors` |  |
| `observed_date` | date |  |  |
| `previous_price` | numeric(12, 2) |  |  |
| `new_price` | numeric(12, 2) |  |  |
| `change_pct` | double |  |  |
| `estimated_weekly_revenue_impact` | double |  | Estimated change in our weekly revenue |
| `severity` | varchar(10) |  |  |
| `needs_review` | boolean |  | True when a person should look |
| `created_at` | datetime |  |  |

### `business_settings`

One row that describes whose data the database holds.

| Column | Type | Key | Notes |
| --- | --- | --- | --- |
| `settings_id` | integer | PK | Always 1 |
| `company_name` | varchar(80) |  |  |
| `origin` | varchar(10) |  | synthetic or business |
| `currency` | varchar(3) |  | Three-letter code |
| `payment_fee_rate` | numeric(6, 4) |  | Share of revenue paid for card and payment fees |
| `default_return_rate` | numeric(6, 4) |  | Used when a product has no return history |

### `data_imports`

Every import of company data. Restoring one makes it active again.

| Column | Type | Key | Notes |
| --- | --- | --- | --- |
| `import_id` | integer | PK |  |
| `source_name` | varchar(120) |  | File names or database |
| `actor` | varchar(80) |  | Who imported it |
| `status` | varchar(12) |  | active, superseded or rolled_back |
| `quality_score` | integer |  | 0 to 100 |
| `report` | jsonb |  | Problems, readiness and row counts |
| `directory` | text |  | Folder with the accepted rows |
| `created_at` | datetime |  |  |

### `workflow_runs`

Runs reported by n8n.

| Column | Type | Key | Notes |
| --- | --- | --- | --- |
| `workflow_run_id` | integer | PK |  |
| `workflow_name` | varchar(60) |  |  |
| `execution_key` | varchar(120) | unique | Unique per run, prevents double logging |
| `status` | varchar(10) |  | running, success or failed |
| `details` | jsonb |  |  |
| `started_at` | datetime |  |  |
| `finished_at` | datetime |  | May be empty |

### `data_quality_issues`

Input rows rejected by validation.

| Column | Type | Key | Notes |
| --- | --- | --- | --- |
| `issue_id` | integer | PK |  |
| `table_name` | varchar(60) |  |  |
| `rule` | varchar(60) |  | Validation rule that failed |
| `record_key` | varchar(120) |  | Identifies the rejected row |
| `observed_value` | text |  | The value that failed |
| `detected_at` | datetime |  |  |

### `ai_usage`

Token use and cost of each Claude call.

| Column | Type | Key | Notes |
| --- | --- | --- | --- |
| `usage_id` | integer | PK |  |
| `model` | varchar(60) |  |  |
| `prompt_version` | varchar(20) |  |  |
| `input_tokens` | integer |  |  |
| `output_tokens` | integer |  |  |
| `cache_read_tokens` | integer |  |  |
| `cost_usd` | double |  | Estimated from published prices |
| `outcome` | varchar(20) |  | How the call ended |
| `created_at` | datetime |  |  |

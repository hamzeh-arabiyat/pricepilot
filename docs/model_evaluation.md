# Model evaluation

All results use the full synthetic market (1,000 products, 104 weeks, seed 20241202) and can be reproduced with `.\scripts\tasks.ps1 full`.

## 1. Demand forecast

**Setup.** The horizon is four weeks and every sales feature is at least four weeks old. Models are compared on four consecutive validation periods, each time training only on earlier weeks. The final 13 weeks are then scored once.

| Model | Validation WAPE | Test WAPE, weekly | Test WAPE, 4-week product | MAE | RMSE | Bias |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| Seasonal naive (same week last year) | 84.6% | 86.9% | 40.0% | 1.89 | 3.55 | +14.9% |
| 13-week moving average | 62.0% | 65.4% | 29.5% | 1.42 | 2.48 | +8.8% |
| **Poisson regression** | 57.1% | **59.6%** | **20.8%** | 1.29 | 2.23 | +0.3% |
| Random forest | 58.3% | 60.8% | 22.6% | 1.32 | 2.33 | +3.5% |
| XGBoost | 57.3% | 59.9% | 21.7% | 1.30 | 2.29 | +0.3% |
| *Perfect model (noise only)* | | *56.9%* | *15.5%* | | | |

WAPE is total absolute error divided by total units. The weekly column is by product and region. The four-week column is by product, the level at which prices are set.

**Selection.** The simplest model within 1% of the best validation error wins. The Poisson regression had the lowest validation error, just ahead of XGBoost, and is also the simpler of the two, so it was chosen. The test weeks play no part in the choice.

**Why weekly error looks high.** A typical product sells one or two units a week in a region, so chance dominates. The simulator shows that even a perfect model would miss by 56.9%.

## 2. Elasticity

Scored against the hidden truth, which only the evaluation code can read.

| Measure | Result |
| --- | ---: |
| Average estimate, true average | -2.58, -2.67 |
| Correlation with the truth across products | 0.80 |
| Typical error (RMSE), own data only | 0.92 |
| Typical error (RMSE), after shrinkage | 0.41 |
| Truth inside the 95% interval | 93.4% |
| Typical error by label: high, medium, low reliability | 0.34, 0.44, 0.48 |

These are simple averages over products. The [methodology](econometric_methodology.md) quotes the pooled model (-2.65 against -2.72), where products with more sales count for more.

## 3. Pricing strategies

**Setup.** The last 24 weeks are replayed. Every four weeks all models are refitted using only earlier data, and each strategy sets prices. All strategies meet the same customers, demand shocks, costs, competitor prices and ordering rules, and all share the 10% change limit. The baseline is repeated with 20 seeds and each other condition with 8. "Existing prices" is the path that management's own rule produces, including its normal reactions to cost.

| Strategy | Contribution | 95% interval | Units | Revenue | Gross margin | Stockout rate |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| Existing prices | baseline | | baseline | baseline | 34.6% | 1.4% |
| Cost-plus | +0.3% | +0.3% to +0.4% | +3.5% | +3.7% | 33.6% | 1.5% |
| Competitor matching | -7.5% | -7.6% to -7.4% | +19.1% | +13.2% | 29.1% | 2.4% |
| Fixed margin | +0.3% | +0.2% to +0.4% | +2.1% | -0.6% | 34.9% | 1.6% |
| Rule-based | -1.6% | -1.7% to -1.6% | +6.7% | +5.2% | 32.6% | 1.7% |
| **PricePilot** | +2.4% | +2.4% to +2.5% | +4.4% | -1.1% | 35.7% | 1.4% |
| Perfect information | +4.1% | +4.1% to +4.2% | +4.6% | +0.1% | 35.8% | 1.4% |

PricePilot's revenue falls while its contribution rises because it keeps more of each sales dollar: 32.1 cents of contribution, against 31.0 cents at existing prices.

Stockout rate here is the share of product-region weeks with unmet demand.

### Every condition tested

| Condition | PricePilot | 95% interval | Units | Worst seed | Best simple rule |
| --- | ---: | ---: | ---: | ---: | ---: |
| Baseline | +2.4% | +2.4% to +2.5% | +4.4% | +2.2% | Cost-plus +0.3% |
| Competitor prices -10% | +1.5% | +1.3% to +1.6% | +4.5% | +1.3% | Cost-plus +0.4% |
| Supplier costs +15% | +4.6% | +4.4% to +4.8% | +4.4% | +4.2% | **Cost-plus +20.4%** |
| Demand -20% | +2.4% | +2.2% to +2.6% | +4.4% | +2.1% | Fixed margin +0.4% |
| Strong season | +2.7% | +2.5% to +2.8% | +3.9% | +2.5% | Fixed margin +0.3% |
| Excess inventory | +2.4% | +2.3% to +2.5% | +4.3% | +2.2% | Fixed margin +0.5% |
| Supply disruption | +3.2% | +3.0% to +3.4% | +4.5% | +2.9% | Fixed margin -1.6% |
| Elasticities understated 30% | +2.5% | +2.3% to +2.6% | +4.1% | +2.3% | Cost-plus +0.3% |
| Elasticities overstated 30% | +0.1% | 0.0% to +0.2% | +6.5% | -0.1% | **Cost-plus +0.3%** |
| True demand is linear | +2.3% | +2.1% to +2.4% | +5.1% | +2.0% | Rule-based +0.3% |
| True demand is kinked at rivals' price | +2.8% | +2.7% to +2.9% | +5.8% | +2.7% | **Cost-plus +4.3%** |
| Rivals copy half of our moves | +2.7% | +2.5% to +2.9% | +4.3% | +2.3% | Fixed margin -0.4% |
| Volume floor reset each cycle | +3.4% | +3.3% to +3.6% | -4.0% | +3.3% | Cost-plus +0.3% |
| No volume floor | +3.9% | +3.8% to +4.0% | -9.4% | +3.7% | Cost-plus +0.3% |
| Costs +15%, no volume floor | +8.7% | +8.5% to +8.9% | -9.1% | +8.3% | **Cost-plus +20.4%** |

Bold marks the conditions in which a simple rule beat PricePilot. The last eight rows break one of its assumptions or change the volume policy.

### Where PricePilot loses

**Costs jump 15%.** Cost-plus gains +20.4% and loses 25% of its units. PricePilot's limits hold it back. Removing them one at a time shows by how much:

| PricePilot's limits | Contribution | Units | With perfect information |
| --- | ---: | ---: | ---: |
| Default limits | +4.6% | +4.4% | +6.6% |
| No volume floor | +8.7% | -9.1% | +10.8% |
| Also no past-price range | +13.3% | -14.8% | +16.2% |
| Also no competitor premium limit | +19.1% | -25.9% | +24.1% |

The limits explain most of the gap. They treat last year's prices as a guide to this year's, and a sudden cost jump breaks that assumption. After a shock like this, a person should review the limits. Reproduce the table with `uv run --no-sync python scripts/cost_shock_limits.py`.

Two cautions apply. Existing prices do not react to the added shock, so every gain in this condition is inflated. And losing a quarter of all units would have consequences that a 24-week simulation cannot show.

**Elasticities overstated by 30%.** The engine then believes customers are more price sensitive than they are, cuts too many prices and gives up margin. The gain falls to +0.1%. Understating by 30% does much less harm, because the limits stop large increases.

**Demand kinked at rivals' price.** If customers react much more strongly above the competitors' price, cost-plus earns more: +4.3% against +2.8%.

### Five different markets

The 95% intervals above cover luck with customers inside one market. To test whether the result depends on that market, five more were generated with different products, costs, competitors and elasticities. Everything was re-estimated each time.

| Market | PricePilot | Units | Best simple rule | Perfect information |
| ---: | ---: | ---: | ---: | ---: |
| 1 | +3.2% | +1.7% | Fixed margin +1.2% | +4.4% |
| 2 | +2.0% | +1.1% | Fixed margin +0.2% | +3.6% |
| 3 | +4.1% | +0.1% | Fixed margin +1.6% | +5.5% |
| 4 | +3.7% | -0.6% | Fixed margin +1.5% | +5.3% |
| 5 | +2.8% | +2.2% | Fixed margin +1.5% | +4.0% |

PricePilot gained between +2.0% and +4.1% and beat every simple rule in all five. The spread between markets is much wider than the interval within one market. Reproduce the table with `uv run --no-sync python scripts/market_robustness.py`.

## How to read these numbers

They show that the method works when the world behaves roughly as assumed, and how it breaks when the world does not. They do not predict the gain in a real company.

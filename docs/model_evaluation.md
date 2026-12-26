# Model evaluation

All results use the full synthetic market (1,000 products, 104 weeks, seed 20241202) and can be reproduced with `.\scripts\tasks.ps1 full`.

## 1. Demand forecast

**Setup.** The horizon is four weeks and every sales feature is at least four weeks old. Models are compared on four consecutive validation periods, each time training only on earlier weeks. The final 13 weeks are then scored once.

Each forecast is scored as it would be made live: the price of four weeks earlier is held and no promotion is assumed. Scoring with the prices later charged would look better (20.8% instead of 23.5%), but it leaks, because managers change prices in response to demand.

| Model | Validation WAPE | Test WAPE, weekly | Test WAPE, 4-week product | MAE | RMSE | Bias |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| Seasonal naive (same week last year) | 84.6% | 86.9% | 40.0% | 1.89 | 3.55 | +14.9% |
| 13-week moving average | 62.0% | 65.4% | 29.5% | 1.42 | 2.48 | +8.8% |
| **Poisson regression** | 58.5% | **61.2%** | **23.5%** | 1.33 | 2.33 | -1.8% |
| Random forest | 59.5% | 62.4% | 25.1% | 1.36 | 2.43 | +1.0% |
| XGBoost | 58.6% | 61.5% | 24.1% | 1.34 | 2.36 | -1.5% |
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

**Setup.** The last 24 weeks are replayed. Every four weeks all models are refitted using only earlier data, and each strategy sets prices. All strategies meet the same customers, demand shocks, costs, competitor prices and ordering rules, and all share the 10% change limit. The baseline is repeated with 20 seeds and each other condition with 8.

"Existing pricing" is not a frozen price list. It is the rule management used to create the historical prices, run live inside each simulation, so it reacts to the same costs, competitors and demand as every other strategy.

| Strategy | Contribution | 95% interval | Units | Revenue | Gross margin | Stockout rate | Price changes |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| Existing pricing | baseline | | baseline | baseline | 34.8% | 1.3% | 3,574 |
| Cost-plus | +0.2% | +0.2% to +0.3% | +1.7% | +1.7% | 34.3% | 1.4% | 3,547 |
| Competitor matching | -7.7% | -7.8% to -7.6% | +19.8% | +13.7% | 29.1% | 2.4% | 4,681 |
| Fixed margin | +0.1% | 0.0% to +0.1% | +2.8% | -0.2% | 34.9% | 1.6% | 3,803 |
| Rule-based | -1.8% | -1.9% to -1.8% | +7.3% | +5.7% | 32.6% | 1.7% | 3,730 |
| **PricePilot** | +3.3% | +3.3% to +3.4% | -2.4% | -2.9% | 36.7% | 1.2% | 1,318 |
| Perfect information | +5.0% | +4.9% to +5.1% | -2.0% | -1.9% | 36.8% | 1.2% | 1,611 |

PricePilot sells less and keeps more of each sales dollar: 33.1 cents of contribution, against 31.2 cents with existing pricing. It also makes fewer than half as many price changes. The cost of changing a price is not counted for any strategy.

Stockout rate here is the share of product-region weeks with unmet demand.

### Every condition tested

| Condition | PricePilot | 95% interval | Units | Worst seed | Best simple rule |
| --- | ---: | ---: | ---: | ---: | ---: |
| Baseline | +3.3% | +3.3% to +3.4% | -2.4% | +3.1% | Cost-plus +0.2% |
| Competitor prices -10% | +4.7% | +4.5% to +4.9% | -7.9% | +4.4% | Cost-plus +2.3% |
| Supplier costs +15% | **-3.9%** | -4.0% to -3.7% | +13.2% | -4.0% | **Cost-plus +1.2%** |
| Demand -20% | +3.2% | +3.1% to +3.4% | -2.1% | +3.0% | Fixed margin +0.2% |
| Strong season | +3.5% | +3.3% to +3.7% | -2.3% | +3.2% | Cost-plus +0.2% |
| Excess inventory | +3.2% | +3.1% to +3.3% | -2.2% | +3.1% | Fixed margin +0.3% |
| Supply disruption | +4.0% | +3.9% to +4.2% | -1.9% | +3.8% | Cost-plus -0.5% |
| Elasticities understated 30% | +3.1% | +2.9% to +3.3% | -2.9% | +2.7% | Cost-plus +0.2% |
| Elasticities overstated 30% | +0.4% | +0.2% to +0.5% | +5.5% | +0.2% | Cost-plus +0.2% |
| True demand is linear | +2.8% | +2.6% to +3.0% | -1.3% | +2.4% | Cost-plus +2.0% |
| True demand is kinked at rivals' price | +3.3% | +3.0% to +3.5% | -1.9% | +3.0% | Rule-based +2.4% |
| Rivals copy half of our moves | +3.6% | +3.4% to +3.7% | -1.2% | +3.4% | Cost-plus -0.4% |
| Volume floor at starting prices | +2.2% | +2.1% to +2.3% | +5.3% | +2.0% | Cost-plus +0.2% |
| No volume floor | +3.9% | +3.8% to +4.0% | -9.3% | +3.7% | Cost-plus +0.2% |
| Costs +15%, reviews done | +1.4% | +1.3% to +1.5% | +1.6% | +1.2% | Cost-plus +1.2% |

Bold marks the condition in which a simple rule beat PricePilot. The last eight rows break one of its assumptions or change a policy.

### Where PricePilot loses

**Costs jump 15% at once.** PricePilot earns 3.9% less than existing pricing, while plain cost-plus earns 1.2% more. Two policies explain it:

| Policy | PricePilot | Units | With perfect information |
| --- | ---: | ---: | ---: |
| Volume floor at starting prices (the original design) | -12.4% | +43.5% | -10.7% |
| Volume floor at usual margins (the default) | -3.9% | +13.2% | -1.2% |
| Default, and reviewers restore usual margins | +1.4% | +1.6% | +1.8% |

A floor tied to the old volume forbids passing the cost on. Tying it to usual margins removes most of the loss. The rest comes from the roughly 200 products a person must review, which keep their old price in the simulation until someone acts. After a cost shock, clear the review queue first. Even then the engine only matches cost-plus, so cost-plus is the better tool in the first weeks. Reproduce the table with `uv run --no-sync python scripts/cost_shock_limits.py`.

**Elasticities overstated by 30%.** The engine then believes customers are more price sensitive than they are, cuts too many prices and gives up margin. The gain falls to +0.4%, close to cost-plus. Understating by 30% does much less harm, because the limits stop large increases.

**A volume floor is a real choice.** Tying the floor to starting prices instead of usual margins cuts the gain from +3.3% to +2.2%, and units rise by 5.3% instead of falling by 2.4%.

### Five different markets

The 95% intervals above cover luck with customers inside one market. To test whether the result depends on that market, five more were generated with different products, costs, competitors and elasticities. Everything was re-estimated each time.

| Market | PricePilot | Units | Best simple rule | Perfect information |
| ---: | ---: | ---: | ---: | ---: |
| 1 | +3.9% | -2.7% | Cost-plus +0.9% | +5.4% |
| 2 | +2.5% | -3.1% | Cost-plus -0.0% | +4.0% |
| 3 | +4.7% | -2.3% | Fixed margin +1.5% | +6.1% |
| 4 | +3.9% | -3.7% | Fixed margin +1.1% | +5.6% |
| 5 | +3.5% | -3.2% | Fixed margin +1.0% | +4.9% |

PricePilot gained between +2.5% and +4.7% and beat every simple rule in all five. It sold between 2.3% and 3.7% fewer units. The engine was not adjusted to these markets. The spread between markets is much wider than the interval within one market. Reproduce the table with `uv run --no-sync python scripts/market_robustness.py`.

## How to read these numbers

They show that the method works when the world behaves roughly as assumed, and how it breaks when the world does not. They do not predict the gain in a real company.

## Corrections

A critical review in December 2026 found five mistakes in earlier published results. All are fixed, and each has a test.

| Mistake | Effect |
| --- | --- |
| "Existing prices" replayed the historical price list and could not react to a scenario | The baseline gain was overstated (+2.4%; the same engine earns about +2.2%), and the cost shock was reported as +4.6% when it was a loss of about 12% |
| The volume floor blocked cost pass-through, and the live engine measured it differently from the tested one | Both now use the usual-margin floor. This raises the baseline gain to +3.3% and lowers units |
| Forecast accuracy used prices and promotions set after the forecast date | 20.8% became 23.5% |
| The revenue bridge counted mix between categories as volume | Volume effect corrected from -$1.04M to -$0.98M |
| The interval of the average elasticity treated products as independent, although cost changes arrive by supplier | -2.78 to -2.51 became -2.81 to -2.46 |

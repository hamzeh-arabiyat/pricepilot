# Model evaluation

Four kinds of evidence, from weakest to strongest:

| Evidence | What it can show | Section |
| --- | --- | --- |
| Against hidden truth in the project's own simulator | That the method works when its assumptions hold | [2](#2-elasticity), [3](#3-pricing-strategies) |
| On real sales | How good the forecast is outside the simulator | [1](#1-demand-forecast) |
| In markets written by someone else, seen during development | How the engine behaves when assumptions fail | [4](#4-unfamiliar-markets) |
| In sealed markets, run once after the engine was frozen | What to expect from the finished engine | [4](#4-unfamiliar-markets) |

A randomized test in a real company would outrank all four. The [pilot plan](pilot_plan.md) describes one.

Simulator results use the full market (1,000 products, 104 weeks, seed 20241202) and can be reproduced with `.\scripts\tasks.ps1 full`.

## 1. Demand forecast

| | Simulated company | Real sales (UCI) |
| --- | ---: | ---: |
| Chosen model, four-week error | 22.0% | 56.6% |
| 13-week average | 27.9% | 56.2% |
| Same week last year | 36.9% | 81.7% |
| Bias of the chosen model | -1.2% | -5.7% |
| Bias of the 13-week average | +9.6% | -25.5% |

Method, all models, results by category and rejected approaches: [forecasting](forecasting.md).

**Second study.** A new model, not used for prices yet, was developed on the UCI data and then tested once on Walmart's M5 data. There it had 13.3% error, the strongest simple method 14.5% and the original system 15.4%. On UCI it had 45.0%, against 57.3% for the original system after corrections. That period had been seen before, and the new forecast is 16.5% too low there in total. [Research report](forecasting_research.md).

## 2. Elasticity

Scored against the hidden truth, which only the evaluation code can read.

| Measure | Result |
| --- | ---: |
| Average estimate, true average | -2.66, -2.67 |
| Correlation with the truth across products | 0.80 |
| Typical error (RMSE), own data only | 0.90 |
| Typical error (RMSE), after shrinkage | 0.40 |
| Truth inside the 95% interval | 95.3% |
| Typical error by label: high, medium, low reliability | 0.34, 0.43, 0.43 |

These are simple averages over products. The [methodology](econometric_methodology.md) quotes the pooled model (-2.71 against -2.72), where products with more sales count for more. It also reports fresh markets, where coverage is nearer 93%.

## 3. Pricing strategies

**Setup.** The last 24 weeks are replayed. Every four weeks all models are refitted using only earlier data, and each strategy sets prices. All strategies meet the same customers, demand shocks, costs, competitor prices and ordering rules, and all share the 10% change limit. The baseline is repeated with 20 seeds and each other condition with 8.

"Existing pricing" is not a frozen price list. It is the rule management used to create the historical prices, run live inside each simulation, so it reacts to the same costs, competitors and demand as every other strategy.

| Strategy | Contribution | 95% interval | Units | Revenue | Gross margin | Stockout rate | Price changes |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| Existing pricing | baseline | | baseline | baseline | 34.8% | 1.3% | 3,574 |
| Cost-plus | +0.1% | 0.0% to +0.2% | +1.7% | +1.7% | 34.3% | 1.4% | 3,547 |
| Cost-plus and 5% higher | +4.4% | +4.3% to +4.5% | -10.3% | -5.5% | 37.5% | 1.0% | 3,666 |
| Competitor matching | -10.4% | -10.5% to -10.3% | +19.8% | +13.7% | 29.1% | 2.4% | 4,681 |
| Fixed margin | 0.0% | -0.1% to +0.1% | +2.8% | -0.2% | 34.9% | 1.6% | 3,803 |
| Rule-based | -2.7% | -2.8% to -2.6% | +7.3% | +5.7% | 32.6% | 1.7% | 3,731 |
| One elasticity for all | +2.7% | +2.6% to +2.8% | -2.7% | -1.4% | 35.8% | 1.3% | 987 |
| **PricePilot** | +2.1% | +2.0% to +2.2% | -1.1% | -0.2% | 35.2% | 1.3% | 694 |
| Perfect information | +4.2% | +4.1% to +4.3% | -1.5% | +0.4% | 35.6% | 1.3% | 786 |

PricePilot sells slightly less and keeps more of each sales dollar: 27.1 cents of contribution, against 26.5 cents with existing pricing. It makes a fifth as many price changes. Contribution here is after $5 for each change, so part of the gain is saved work: without that cost PricePilot earns +1.7%, one elasticity +2.3%, and perfect information +3.8%.

**Two simpler strategies beat it here.**

- *One elasticity for all* is the same engine given one average elasticity. It earns more here, +2.7%, and loses more units. In five other generated markets the order was reversed: product-level estimates won every time, by 0.3 to 0.7 points ([table](#five-versions-of-the-same-simulator)). The advantage of estimating each product is real there, but small.
- *Cost-plus and 5% higher* earns +4.4% and loses a tenth of all units. Simulated customers never leave for good, so this market rewards any price increase. Do not read it as advice.

Stockout rate here is the share of product-region weeks with unmet demand.

### Every condition tested

| Condition | PricePilot | 95% interval | Units | Worst seed | Best simple rule |
| --- | ---: | ---: | ---: | ---: | ---: |
| Baseline | **+2.1%** | +2.0% to +2.2% | -1.1% | +1.8% | **One elasticity for all +2.7%** |
| Competitor prices -10% | **+4.8%** | +4.6% to +5.1% | -6.5% | +4.4% | **One elasticity for all +5.3%** |
| Supplier costs +15% | **-5.2%** | -5.4% to -5.1% | +13.6% | -5.5% | **Cost-plus +1.2%** |
| Demand -20% | **+2.1%** | +1.9% to +2.3% | -0.8% | +1.8% | **One elasticity for all +2.7%** |
| Strong season | **+2.1%** | +1.9% to +2.4% | -0.9% | +1.8% | **One elasticity for all +2.8%** |
| Excess inventory | **+2.1%** | +1.9% to +2.3% | -0.9% | +1.8% | **One elasticity for all +2.7%** |
| Supply disruption | **+2.2%** | +2.0% to +2.4% | -0.8% | +1.9% | **One elasticity for all +2.3%** |
| Elasticities understated 30% | +2.3% | +2.1% to +2.5% | -1.8% | +1.9% | One elasticity for all +1.7% |
| Elasticities overstated 30% | +2.1% | +1.9% to +2.3% | +2.1% | +1.7% | Cost-plus 0.0% |
| True demand is linear | +4.6% | +4.3% to +4.8% | +1.0% | +4.0% | One elasticity for all +3.3% |
| True demand is kinked at rivals' price | **+2.4%** | +2.1% to +2.7% | -0.9% | +1.8% | **One elasticity for all +4.0%** |
| Rivals copy half of our moves | **+1.7%** | +1.4% to +1.9% | -0.1% | +1.4% | **One elasticity for all +2.0%** |
| Volume floor at starting prices | **+0.8%** | +0.6% to +1.0% | +2.7% | +0.5% | **One elasticity for all +1.0%** |
| No volume floor | +5.1% | +4.9% to +5.3% | -7.8% | +4.8% | One elasticity for all +4.3% |
| Costs +15%, reviews done | **+0.8%** | +0.6% to +0.9% | +4.5% | +0.5% | **Cost-plus +1.2%** |

Bold marks conditions in which a simpler strategy beat PricePilot. *Cost-plus and 5% higher* is left out of the last column, because it beats almost everything (+2.8% to +7.1%) by giving up 8% to 15% of units. The last eight rows break one of its assumptions or change a policy.

### Where PricePilot loses

**Costs jump 15% at once.** PricePilot earns 5.2% less than existing pricing, while plain cost-plus earns 1.2% more.

| Policy | PricePilot | Units | Cost-plus | Perfect information |
| --- | ---: | ---: | ---: | ---: |
| Volume floor at starting prices | -21.7% | +42.3% | +1.2% | -20.2% |
| Default: floor at usual margins | -5.2% | +13.6% | +1.2% | -4.8% |
| Default, and reviewers restore usual margins at once | +0.8% | +4.5% | +1.2% | +1.1% |
| Also no volume floor | +0.8% | +4.5% | +1.2% | +1.1% |

Almost all of the loss comes from products that end up below cost with limits that contradict each other: the price that restores a margin is more than 10% away. They wait for a person and keep their old price in the simulation until someone acts. The review list now shows the largest permitted step for them, but nothing is changed without a decision, so these figures stay as they are. After a cost shock, clear the review queue first, or use cost-plus for the first weeks. Reproduce the table with `uv run --no-sync python scripts/cost_shock_limits.py`.

**A volume floor is a real choice.** Tying the floor to starting prices instead of usual margins cuts the gain from +2.1% to +0.8%. Removing it raises the gain to +5.1% and loses 7.8% of units.

### Five versions of the same simulator

The intervals above cover luck with customers inside one market. Five more markets were generated with different products, costs, competitors and elasticities, and everything was re-estimated each time.

| Market | PricePilot | Units | One elasticity for all | Cost-plus | Cost-plus and 5% higher | Perfect information |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| 1 | +3.6% | -2.4% | +3.2% | +0.9% | +5.1% | +5.3% |
| 2 | +1.9% | -1.1% | +1.6% | -0.1% | +4.7% | +3.5% |
| 3 | +3.3% | -1.1% | +2.6% | +0.4% | +5.4% | +5.0% |
| 4 | +3.8% | -2.8% | +3.2% | +1.0% | +5.7% | +5.3% |
| 5 | +3.4% | -3.1% | +3.2% | +1.0% | +5.7% | +4.7% |
| **Average** | **+3.2%** | -2.1% | +2.8% | +0.6% | +5.3% | +4.7% |

The gain ranges from +1.9% to +3.8%, far more than the interval within one market suggests. The main market above lies near the low end. All five still share the simulator's assumptions, which is why the next section exists. Reproduce the table with `uv run --no-sync python scripts/market_robustness.py`.

## 4. Unfamiliar markets

**Setup.** Two sets of markets were written by two separate AI agents that saw only a [short interface](../evaluation/interface.py), never the engine. They contain substitutes, customer segments, price thresholds, inflation, new products, wrong records and other behavior the engine does not model. Each market has three product catalogues of 300 products and five sequences of customer luck, over 24 weeks. The engine is retrained every four weeks on what it caused itself. Contribution is after refunds and after $5 for each price change. The [protocol](../evaluation/PROTOCOL.md) was written first.

A market counts as a success if the average gain is positive and at least 80% of runs are.

### Development markets: used to improve the engine

| Market | Earlier version | This version | Without the cost of changes | Runs better | Cost-plus | Success |
| --- | ---: | ---: | ---: | ---: | ---: | --- |
| Substitution between brands | +0.4% | +1.8% | +1.4% | 100% | +1.3% | Yes |
| Customer segments | -0.1% | +1.1% | +0.8% | 93% | +0.3% | Yes |
| Cost shock | -6.5% | -0.4% | -0.6% | 53% | +3.2% | No |
| Sparse and messy data | +1.4% | +2.3% | +0.6% | 93% | -0.1% | Yes |
| Ordinary | -0.6% | -0.2% | -0.5% | 27% | -0.4% | No |

The earlier version failed here, and that led to most changes in the pricing logic: cost pass-through, stronger evidence for cuts, a minimum gain in dollars, and outside evidence for thin data. These figures are therefore flattering.

### Sealed markets: run once, after freezing

The fingerprint of the file was published before the run, and the engine was tagged `frozen-v4` first.

| Market | PricePilot | Without the cost of changes | Runs better | Worst run | Units | Cost-plus | Fixed prices | Success |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | --- |
| Settled local trade | -0.3% | -0.3% | 7% | -0.8% | +2.0% | -0.2% | -0.1% | No |
| Garage accounts and walk-in customers | -0.3% | -0.4% | 40% | -1.4% | +1.8% | -0.3% | -0.3% | No |
| Online price comparison | -0.2% | -0.4% | 40% | -1.2% | +0.1% | -0.4% | -0.6% | No |
| Supply disruption and inflation | -0.1% | -0.2% | 33% | -1.2% | +4.4% | -0.9% | +0.1% | No |
| Competing variants, new products, changing taste | -0.9% | -1.0% | 13% | -2.9% | +2.3% | -0.5% | -0.2% | No |
| Slow-moving specialist parts | +2.8% | +0.1% | 100% | +1.5% | +3.6% | +1.0% | +2.8% | Yes |

**What this means.**

- PricePilot met the success rule in one market of six, and **not because of better prices**. The managers there changed 805 prices, at $5 each, and PricePilot changed 9. Without that cost its gain is +0.1%, better in only 53% of runs. A frozen price list did equally well.
- Judged on prices alone, it met the rule in none of the six.
- **Doing nothing was at least as good.** A frozen price list beat PricePilot in three markets, was nearly equal in two and clearly worse in one. On average it earned +0.3% more than the managers, PricePilot +0.2%.
- **None of the first projected gain appeared.** In its first round it projected $3,260 of extra contribution over the six markets. Measured the same way, after the cost of the changes, it lost $222. Before that cost it gained $199.
- The cause is the measurement of price sensitivity, not the pricing logic ([test below](#why-it-failed)).
- Over the six markets the average change is +0.2%, with a 95% interval from -1.2% to +1.6%. The test cannot tell it from zero.
- The damage is small. Its limits and evidence tests keep it from changing much when it knows little.
- After all costs it did better than cost-plus in four of the six, in one of them by almost nothing.
- The managers in these markets already price sensibly. There is less to gain than in the project's own simulator, where the old rule leaves prices too low.

The other measures that the protocol asks for:

| Market | Price changes | Managers' changes | Contribution expected in the 13 weeks after | First projection | Appeared | The three catalogues |
| --- | ---: | ---: | ---: | ---: | ---: | --- |
| Settled local trade | 34 | 153 | 0.0% | $401 | -$39 | -0.2%, -0.5%, -0.1% |
| Garage accounts and walk-in customers | 54 | 263 | +0.1% | $441 | -$37 | -0.2%, 0.0%, -0.6% |
| Online price comparison | 58 | 398 | -0.4% | $500 | $278 | -0.4%, +0.2%, -0.3% |
| Supply disruption and inflation | 182 | 298 | -0.7% | $758 | -$137 | +0.4%, -0.4%, -0.3% |
| Competing variants, new products, changing taste | 47 | 258 | -0.4% | $1,147 | -$278 | -0.6%, -0.1%, -1.9% |
| Slow-moving specialist parts | 9 | 805 | +0.4% | $12 | -$8 | +2.6%, +3.2%, +2.7% |

### Why it failed

How well the engine estimated price sensitivity there, compared with a rank correlation of about 0.8 in the project's own simulator:

| Market | True average | Estimated average | Rank correlation | Average error of a product | 95% intervals that hold the truth | Low reliability |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| Settled local trade | -2.98 | -3.10 | 0.28 | 0.70 | 94% | 80% |
| Garage accounts and walk-in customers | -2.38 | -2.90 | 0.11 | 0.81 | 90% | 62% |
| Online price comparison | -2.68 | -2.87 | 0.26 | 0.97 | 82% | 50% |
| Supply disruption and inflation | -3.08 | -2.41 | 0.36 | 0.91 | 79% | 52% |
| Competing variants, new products, changing taste | -2.95 | -3.07 | 0.26 | 0.88 | 93% | 58% |
| Slow-moving specialist parts | -2.45 | -2.73 | 0.35 | 0.77 | 95% | 73% |
| **Average** | -2.75 | -2.85 | **0.27** | 0.84 | 89% | 63% |

A rank correlation of 0.27 means the engine knew little about which products are more price sensitive than others. To see whether that explains the result, the same runs were repeated with the **true** sensitivities given to the engine and marked as certain. Everything else, forecasts included, stayed the same. This is a diagnosis made after the sealed test, not a result a company could get.

| Market | PricePilot | Runs better | With true sensitivities | Runs better |
| --- | ---: | ---: | ---: | ---: |
| Settled local trade | -0.3% | 7% | 0.0% | 53% |
| Garage accounts and walk-in customers | -0.3% | 40% | +1.0% | 100% |
| Online price comparison | -0.2% | 40% | +2.1% | 100% |
| Supply disruption and inflation | -0.1% | 33% | +0.4% | 73% |
| Competing variants, new products, changing taste | -0.9% | 13% | +2.1% | 100% |
| Slow-moving specialist parts | +2.8% | 100% | +3.2% | 100% |
| **Average** | **+0.2%** | | **+1.5%** | |

With true sensitivities the engine meets the success rule in four markets instead of one, and 53% of its first projected gain appears instead of none. So the pricing logic carries over to unfamiliar markets, and the estimates do not. Better optimization alone would not repair that. Better evidence on price sensitivity would, and the surest source is a [randomized price test](pilot_plan.md).

The repeat also ran every published contestant again with the present engine (version 5). All 360 runs came out identical to the published ones. Version 5 only adds suggestions and explanations for the person who reviews a price.

### How far to trust this test

The 15 runs of a market are three catalogues with five sequences of luck each, so they are not 15 independent tests. The last column of the table of other measures shows the catalogues apart. The true averages lie between -2.4 and -3.1, close to the engine's starting assumption of -2.62, so the average level was not a hard test. The author's records put the fingerprint online 40 minutes before the run, on 26 December 2026. The repository was recreated on 27 December, which removed GitHub's log of that day, so this order cannot be proved.

The sealed markets are now public and retired. No setting was changed after the run, and any future claim needs a new sealed set. Full results: [docs/results/markets](results/markets). Repeat both runs with `uv run --no-sync python -m evaluation.run_markets evaluation/markets/holdout.py --set holdout --label repeat --informed`.

## How to read these numbers

The simulator shows that the parts work together as designed. The sealed markets show that this is not enough to earn more in a market with different customers. Neither predicts the result in a real company.

## Corrections

Reviews in December 2026 found these mistakes in earlier published, drafted or frozen results. All are fixed, and those in the code have a test.

| Mistake | Effect |
| --- | --- |
| "Existing prices" replayed the historical price list and could not react to a scenario | The baseline gain was overstated (+2.4%; the same engine earns about +2.2%), and the cost shock was reported as +4.6% when it was a loss of about 12% |
| The volume floor blocked cost pass-through, and the live engine measured it differently from the tested one | Both now use the usual-margin floor. This raises the baseline gain to +3.3% and lowers units |
| Forecast accuracy used prices and promotions set after the forecast date | 20.8% became 23.5% |
| The revenue bridge counted mix between categories as volume | Volume effect corrected from -$1.04M to -$0.98M |
| The interval of the average elasticity treated products as independent, although cost changes arrive by supplier | -2.78 to -2.51 became -2.81 to -2.46 |
| Dropping the weeks that ran out of stock removed weeks of high demand | Average elasticity error in fresh markets fell from +0.11 to +0.03 |
| "A 13-week test" counted a single last week as a four-week block | The test now covers 12 weeks |
| The volume floor counted a $7 filter like a $340 tire | Volume is now valued at today's prices |
| The gain ignored refunds, payment fees and the cost of changing prices | Together with stricter evidence rules, the simulated gain fell from +3.3% to +2.1% |
| The share of the projected gain that appeared in the sealed markets compared a projection after the cost of price changes with a result before it | 6% became none (-$222 of $3,260). Found by a separate review |
| The text said that the cost of a price change was not counted in the main table, but it was | The gain is +2.1% with it and +1.7% without |
| Return rates from the database were rounded down to zero for 991 of 1,000 products (integer division). Found by recalculating the SQL reports in Python | Contribution was overstated by about 7%, and the simulated gain fell from +2.15% to +2.09%. The unfamiliar markets do not use the database and are not affected |

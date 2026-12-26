# Limitations

Read this before quoting any result.

## The data is simulated

- No figure describes a real company. Simulated profit is not evidence of real profit.
- The simulator's design favors some methods. In the base case both the simulated customers and the model use constant elasticity. The backtest adds linear demand, kinked demand and competitor reactions, but these are only some of the ways reality could differ.
- Real data has problems that the simulator leaves out: returns, credits, product substitutions, changing pack sizes, wrong cost records, and negotiated contracts.

## Elasticity

- The cost instrument is valid only if supplier costs do not affect demand except through our price.
- The estimates lean slightly towards zero (average bias +0.09), and the 95% intervals cover the truth 93.4% of the time.
- The interval of the average elasticity comes from [resampling suppliers](econometric_methodology.md#how-wide-is-the-interval-really). Category and product intervals still treat products as independent, so they are somewhat too narrow.
- 109 of 1,000 products have low reliability. They go to manual review.
- Dropping stockout weeks removes some of the strongest weeks of demand.
- Hidden truth was used during development to find specification errors. A real analyst could not do that.

## Forecast

- Weekly product-region sales are mostly luck: a perfect model would still have a WAPE of 57%.
- Accuracy is measured with today's price held and no promotion, as in a live forecast. A business that knows its promotion calendar could do better.
- The horizon is four weeks. The model does not support annual planning.

## Optimization and backtest

- The volume floor and the profit goal pull against each other. Without the floor, simulated profit rises further and units fall by about 9%.
- When costs jump 15% at once, PricePilot earns 3.9% less than existing pricing, because about a fifth of the products wait for a person at their old price. See [where PricePilot loses](model_evaluation.md#where-pricepilot-loses).
- The volume floor was redefined after a review of the backtest showed that loss. The change was made with the simulator in view, so the five separate markets are the fairer test of it.
- If elasticities are overstated by 30%, almost all of the gain disappears.
- Products are treated as independent. There is no cannibalization and no basket effect.
- The backtest covers 24 weeks. Losing customers over a longer period is not modeled.
- Confidence intervals in the backtest cover customer randomness in one market. They do not cover the chance that the simulator is wrong. [Five separate markets](model_evaluation.md#five-different-markets) show how much results vary between markets.

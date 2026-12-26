# Limitations

Read this before quoting any result.

## The data is simulated

- No figure describes a real company. Simulated profit is not evidence of real profit.
- The simulator's design favors some methods. In the base case both the simulated customers and the model use constant elasticity. The backtest adds linear demand, kinked demand and competitor reactions, but these are only some of the ways reality could differ.
- Real data has problems that the simulator leaves out: returns, credits, product substitutions, changing pack sizes, wrong cost records, and negotiated contracts.

## Elasticity

- The cost instrument is valid only if supplier costs do not affect demand except through our price.
- The estimates lean slightly towards zero (average bias +0.10), and the 95% intervals cover the truth 89.7% of the time.
- 138 of 1,000 products have low reliability. They go to manual review.
- Dropping stockout weeks removes some of the strongest weeks of demand.
- Hidden truth was used during development to find specification errors. A real analyst could not do that.

## Forecast

- Weekly product-region sales are mostly luck: a perfect model would still have a WAPE of 57%.
- The horizon is four weeks. The model does not support annual planning.

## Optimization and backtest

- The volume floor and the profit goal pull against each other. Without the floor, simulated profit rises further and units fall by almost 10%.
- The limits restrain the engine when costs jump. In that scenario simple cost-plus earned far more contribution, at the price of a quarter of its units. See [where PricePilot loses](model_evaluation.md#where-pricepilot-loses).
- "Existing prices" do not react to the extra shock in the cost scenario, which inflates every gain in it.
- If elasticities are overstated by 30%, almost all of the gain disappears.
- Products are treated as independent. There is no cannibalization and no basket effect.
- The backtest covers 24 weeks. Losing customers over a longer period is not modeled.
- Confidence intervals in the backtest cover customer randomness in one market. They do not cover the chance that the simulator is wrong. [Five separate markets](model_evaluation.md#five-different-markets) show how much results vary between markets.

## AI assistant

- The live Claude integration was tested with a simulated client. **No real API call was made**, because calls cost money.
- The number check finds invented figures. It cannot tell when a correct figure is used in a wrong sentence.
- Offline answers are templates chosen by keyword. They cover the common questions, not every question.

## Engineering

- Docker Compose and the CI workflow were validated but not run, because the development machine has no Docker and nothing was pushed to GitHub.
- Slack and email delivery were never tested.
- One API key protects all writes. There are no user accounts or roles, so the name recorded with an approval is whatever the caller supplies.
- API filters run in memory. That is fine for 1,000 products and would need to move into SQL for 100,000.
- The answer cache and request limit are per process.

# Evaluation protocol

These rules were written before the tests were run. A result that disappoints stays published. If a test leads to a change in the system, that test counts as development from then on, and a new unseen test is needed for any new claim.

## A. Forecasts on real sales

**Data.** [UCI Online Retail II](https://archive.ics.uci.edu/dataset/502/online+retail+ii): 1.07 million order lines of a UK online gift wholesaler, December 2009 to December 2011, licence CC BY 4.0. It has no product cost, stock or competitor prices, so it can test forecasts and nothing else. It says nothing about profit.

**Cleaning.** All rules use only the line itself or data before the test period.

1. Exact duplicate lines are dropped, because the two yearly sheets overlap.
2. Only product codes of five digits with optional letters are kept. Postage, fees, samples and adjustments are removed.
3. Lines with a price of zero or less are dropped.
4. Cancelled orders (invoice starting with "C") are not negative demand. A sale is removed when the same customer cancelled the same quantity of the same product within 30 days, since it never shipped. Other returns are ignored.
5. Weeks start on Monday. Incomplete first and last weeks are dropped.
6. The price of a week is the median line price, carried forward through weeks without sales.
7. A product is included if it was first sold at least 52 weeks before the test period, sold in at least 26 weeks, and sold in the 13 weeks before the test period.

**Test.** The last 12 complete weeks are the test period. Model choice uses four earlier four-week folds. The candidates, features and selection rule are those of the product. The main measure is WAPE of product totals over four-week blocks, compared with a 13-week moving average and with last year's sales. Bias and results by sales volume are reported too.

## B. Pricing in unfamiliar markets

PricePilot and its own simulator share assumptions about demand. Two sets of test markets remove that comfort. Each was written by a separate author who saw only [interface.py](interface.py), never the pricing engine or its results.

| Set | Use |
| --- | --- |
| Development markets | May guide changes. Results are reported as development results |
| Holdout markets | Sealed. The developers do not read them. Their SHA-256 fingerprint is committed first, then the system is frozen, then they run once |

**Contestants.** The present managers' own pricing (the reference), cost-plus at each product's usual margin, a fixed price list, and PricePilot. All see the same history and weekly quotes. PricePilot decides every four weeks and is retrained each time on what it has observed, including the results of its own prices. Items it sends to manual review keep their price or follow the fallback rule of the version under test.

**Runs.** 24 weeks, three product catalogues per market and five sequences of customer luck per catalogue.

**Main measure.** Contribution after refunds and after $5 for each price changed, relative to the present managers' pricing.

**Always reported with it.** Units, the worst run, the number of price changes, contribution expected in the 13 weeks after the test (which exposes gains bought by driving customers away), and projected against realised gain.

**What counts as success.** No average is quoted without the full list of markets. "PricePilot beats the managers" is claimed only for markets in which the mean gain is positive and at least 80% of runs are.

**Sealed file.** The holdout holds six markets. Its SHA-256, taken before any pricing system ran on it:

`126fd3356611678d58fbe83649b575a6af0c777432fe792531e491b951a9948c`

The file itself is published after the single run, so anyone can check the fingerprint and repeat the test.

## Notes added after the run (26 December 2026)

- Both sets were written by AI agents that worked separately from the development of the engine and saw only the interface.
- The success rule counts $5 for each price change. That cost decides the single success, so the [evaluation](../docs/model_evaluation.md#4-unfamiliar-markets) also shows every result without it. The rule itself was not changed.
- "Projected against realised gain" compares two amounts after the cost of price changes. The column `realised_first_gain` in the result files is before that cost. The evaluation subtracts it.
- The folder `holdout_with_truth` is a diagnosis made after the sealed run. It repeats all runs and adds one contestant that knows the true elasticities. It supports no claim about what the product achieves, and nothing in the engine was changed because of it.

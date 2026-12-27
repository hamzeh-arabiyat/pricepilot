# Forecasting

> This page describes the forecast that PricePilot uses. A [second study](forecasting_research.md) found a more accurate method for real sales. It is available as `pricepilot.forecasting.direct` and is not used for prices yet.

The forecast answers one question: how many units will each product sell in the next four weeks if its price stays where it is? The [elasticity model](econometric_methodology.md) answers what happens when the price moves.

## What the model may know

- Every sales feature is at least four weeks old, because the forecast covers four weeks.
- The price is the one of four weeks earlier. No promotion is assumed. Using the prices later charged would look better and would leak, since managers change prices in response to demand.
- Category and region seasonality, brand tier and stock cover are included when the data has them. A column that is completely missing is dropped, never filled with a guess.
- Weeks without stock are excluded from training and scoring. They show a limit on supply, not on demand.

## How a model is chosen

1. Four validation periods of four weeks follow one another. Each model trains only on earlier weeks.
2. The score is WAPE of product totals over four weeks, the level at which prices are set. WAPE is total absolute error divided by total units. Percentage errors per product are avoided because they explode when a product sells one unit.
3. The simplest model within 1% of the best validation score wins.
4. The last 12 weeks are then scored once.

## Results in the simulated company

| Model | Validation | Test, 4-week product | Test, weekly by region | Bias |
| --- | ---: | ---: | ---: | ---: |
| Same week last year | 38.5% | 36.9% | 86.6% | +15.1% |
| 13-week average | 26.3% | 27.9% | 65.8% | +9.6% |
| Seasonal average | 23.8% | 24.0% | 62.8% | +0.5% |
| **Poisson regression** | **21.4%** | **22.0%** | 61.4% | -1.2% |
| Poisson and seasonal average, combined | 21.7% | 22.3% | 61.4% | -0.4% |
| Random forest | 22.3% | 23.4% | 62.6% | +2.3% |
| XGBoost | 21.7% | 22.1% | 61.4% | -1.3% |
| *Perfect model (luck only)* | | *14.9%* | *57.2%* | |

A typical product sells one or two units a week in a region, so the weekly error is mostly luck. Even a perfect model would miss by 57%.

**Where it is weak.** Slow sellers and a few categories are much harder than the average suggests:

| Forecast for four weeks | Error | Bias |
| --- | ---: | ---: |
| Up to 10 units | 40.1% | +9.9% |
| 10 to 40 units | 24.0% | -6.0% |
| Over 40 units | 19.5% | +0.4% |

By category the error runs from 17.8% (filters) to 27.1% (batteries). The governance page shows the full table.

**Are the ranges honest?** The pricing engine draws demand from a range whose width comes from past errors, by sales volume. The width was measured on half of the products and checked on the other half. The 90% range held 88% of four-week totals and the 80% range held 78%, so both are slightly too narrow. On the real data below, the same check gives 84% and 76%.

## Results on real sales

The simulator could flatter a model, so the same code was tested on [UCI Online Retail II](https://archive.ics.uci.edu/dataset/502/online+retail+ii) (Chen, 2019, licence CC BY 4.0). It holds 1,067,371 order lines of a UK online gift wholesaler from December 2009 to December 2011. The cleaning rules were [written down first](../evaluation/PROTOCOL.md).

| Step | Lines removed |
| --- | ---: |
| Exact duplicates | 34,335 |
| Postage, fees, samples and other non-products | 5,980 |
| No positive price | 5,928 |
| Cancellations and corrections | 17,914 |
| Sales cancelled in full within 30 days | 4,399 |
| **Lines used** | **998,815** |

That leaves 1,956 products over 104 weeks. The test covers the last 12 weeks, which include the Christmas peak.

| Model | Validation | Test error | Bias |
| --- | ---: | ---: | ---: |
| Same week last year | 82.0% | 81.7% | +34.8% |
| 13-week average | 55.5% | 56.2% | -25.5% |
| Seasonal average | 54.4% | 62.2% | +4.2% |
| Poisson regression | 56.2% | 55.7% | -15.6% |
| **Poisson and seasonal average, combined** | **53.0%** | **56.6%** | **-5.7%** |
| Random forest | 54.4% | 55.9% | -2.1% |
| XGBoost | 53.5% | 56.1% | +0.5% |

**What this shows.**

- Real sales are far harder: 57% error instead of 22%.
- No method clearly beats a plain 13-week average on size of error. The gain is in bias: the average missed the Christmas peak by a quarter, the combined model by 6%.
- The result in the simulated company does not carry over. Expect to re-evaluate on your own data, and expect a simple average to be hard to beat.
- The first version of this project failed worse here (it chose the 13-week average, with a bias of -25.5%). That result led to the combined model, so this dataset now counts as development data.

**Corrected later.** This evaluation removed cancelled sales with hindsight and chose the products of the validation periods too late. Without that, validation error is 2 to 5 points higher and the chosen model scores 57.3% in the test. The [second study](forecasting_research.md#1-audit-of-the-original-evaluation) lists both versions side by side.

**What it cannot show.** The file has no product costs, stock, promotions or competitor prices. It says nothing about elasticity or profit.

Reproduce it with `python -m evaluation.real_data path/to/online_retail_II.xlsx --label v4`. The data file is not in the repository.

## Methods considered and rejected

| Method | Why not |
| --- | --- |
| Deep learning | A few hundred sales per product over two years. XGBoost already gains nothing over a regression |
| One model per product (ARIMA, exponential smoothing) | Too few sales per product, and new products would have none |
| Croston-type methods for slow sellers | They forecast a flat rate, which the 13-week and seasonal averages already cover. The second study tested them: no better than exponential smoothing |
| Using the forecast model to predict the effect of a price | It learns correlations, including managers raising prices when demand is strong |

## New products and drift

- A product with little history is forecast from its category, region and price tier. Products under 26 weeks also get low elasticity reliability, so demand evidence alone never changes their price.
- `POST /workflows/forecast-refresh`, called daily by n8n, scores the last four weeks as they would have been forecast. It reports `retrain: true` when the error is more than 25% above the error at training or when total bias passes 10%. It warns and does not retrain by itself.

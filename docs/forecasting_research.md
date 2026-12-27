# Forecasting research: second generation

*27 December 2026. Follow-up to the [first forecasting study](forecasting.md), whose code, protocol and results are unchanged.*

## Summary

**Question.** Can the four-week product forecast on real sales be made much more accurate, without weakening the test?

**Answer.** Yes, and the gain holds on held-out data from a second company, Walmart. One of the two hoped-for targets was not met.

| Four-week product totals | Data | Original system | Strongest simple method | New model | Against simple | Against original |
| --- | --- | ---: | ---: | ---: | ---: | ---: |
| **External test, run once** | Walmart M5, 3,036 items | 15.4% | 14.5% | **13.3%** | -8% | -14% |
| External, finer level | Walmart M5, 8,999 items by state | 19.5% | 18.6% | **17.3%** | -7% | -11% |
| Development data | UK wholesaler, 1,956 products | 57.3% | 50.6% | **45.0%** | -11% | -21% |

The numbers are WAPE: total absolute error over total units. Lower is better.

- **The two datasets cannot be compared with each other.** A Walmart item is summed over ten stores and sells steadily. A wholesaler's product depends on a few customers. Only the gap between methods on the same data means something.
- **Error target (below 45%): borderline, not claimed.** The wholesaler's test period gives 45.0%, but earlier work had already looked at it. The mean of eight validation periods is 48.0%.
- **Bias target (within 5%): not met on the wholesaler's data.** The forecast with the lowest error is 16.5% too low in total. Expected demand, the version meant for stock and profit, is 6.3% too low there and 0.5% too low in validation. On M5 all versions are within 4%.
- **The pricing engine still uses the original forecast.** The new model is an addition that has to be chosen.

![Error before and after on both datasets](results/forecast_v2/figures/before_and_after.png)

## 1. Audit of the original evaluation

| Question | Finding |
| --- | --- |
| Do features use the future? | **Yes, slightly.** Sales cancelled within 30 days were removed before the data was split. A forecast could not know that a recent order would be cancelled later. This affected 4,399 of about a million lines |
| Does the choice of products use the future? | **Yes, in validation.** Products were chosen once, at the start of the test. Validation periods months earlier therefore held only products that would survive |
| Are duplicates removed correctly? | **Not quite.** The two yearly sheets overlap by nine days, which explains 22,523 copied lines. Another 11,812 repeated lines within one invoice were dropped too, 0.3% of units |
| Is the horizon used well? | **No.** Every feature was at least four weeks old, also for the first week ahead. This is not a leak, but it wastes the latest three weeks |
| Missing sales, incomplete weeks, discontinued products, aggregation | Correct. Weeks without sales count as zero, dying products stay in the test, partial weeks are dropped |

The rerun rebuilds what was known on each date. Same seven models, same 1,956 products, same outcome:

| Original model | Validation, published | Validation, corrected | Test, published | Test, corrected |
| --- | ---: | ---: | ---: | ---: |
| Same week last year | 82.0% | 86.8% | 81.7% | 81.7% |
| 13-week average | 55.5% | 57.6% | 56.2% | 56.2% |
| Seasonal average | 54.4% | 56.3% | 62.2% | 62.3% |
| Poisson regression | 56.2% | 58.9% | 55.7% | 57.1% |
| **Poisson and seasonal average (chosen)** | **53.0%** | **54.8%** | **56.6%** | **57.3%** |
| Random forest | 54.4% | 58.1% | 55.9% | 56.2% |
| XGBoost | 53.5% | 57.4% | 56.1% | 56.6% |

**Hindsight made validation look 2 to 5 points better than it was.** The test results barely move, and the original choice of model stays the same. All later comparisons use the corrected numbers.

## 2. Where the error came from

Measured with the original model on eight validation periods, before any new model was built. The [full table](results/forecast_v2/error_attribution.csv) has 13 dimensions.

**A few products carry most of the error.** On validation 212 products (10%) make up half of it, 663 (31%) make up 80% and 992 (46%) make up 90%. These are mostly the best sellers: the first 212 also hold 56% of the units.

| Suspected cause | Share of units | Share of error | Verdict |
| --- | ---: | ---: | --- |
| One customer bought over half of the period's units | 21% | 29% | Large part, and mostly unpredictable |
| Season ended: last year these weeks fell by half or more | 12% | 20% | Large part, and **fixable** |
| Not sold for ten days or more | 4% | 12% | Out of proportion, and **fixable** |
| Products that then sold nothing at all | 0% | 6% | Partly fixable |
| Demand is irregular (sold in fewer than 56% of weeks) | 6% | 12% | High error, little weight |
| Christmas products outside the season | 0.9% | 2.4% | Error of 164%, but few units |

**How much is luck?** Customers were redrawn at random around what each really bought. Even a forecast that knew every product's true rate would miss by about 28% in the test and 33% in validation. This is an estimate, but it shows that 0% was never possible and that more than half of the remaining error is probably chance.

## 3. The new model

One model for all products forecasts the **total of the next four weeks directly**, from everything known on that day. It is gradient boosting from scikit-learn, which the project already uses.

- It predicts demand **as a multiple of the product's recent level**, so large and small products teach each other.
- It gives separate answers to separate questions:

| Forecast | Trained for | Use | Error | Bias |
| --- | --- | --- | ---: | ---: |
| **Median** | Smallest absolute error | Accuracy of single products | 48.0% | -15.8% |
| Balanced | Median, moved halfway to a forecast of the whole business | When totals matter too | 49.0% | -6.7% |
| **Expected demand** | Chance of a sale times the expected amount | Stock, revenue, profit | 51.4% | -0.5% |

*Eight validation periods, UK wholesaler. Bias over all periods together.*

**Why two answers?** Demand is skewed by rare large orders. The middle of the range is the best guess for one product, but adding up middles gives too little. No tried method had both the lowest error and no bias.

![Error against bias for every method tried](results/forecast_v2/figures/error_and_bias.png)

**Where the gain comes from** (validation, 59.1% to 48.0%):

| Step | Error |
| --- | ---: |
| Original system | 59.1% |
| New model for expected demand, on equally old data | 53.5% |
| The same, trained for the median | 51.0% |
| The same, with the latest three weeks | 48.0% |

## 4. What was tried

Mean error and mean bias over eight validation periods. The settings were compared on the first four only. Rule: a more complex method must win by more than 1%.

| Idea | Error | Bias | Result |
| --- | ---: | ---: | --- |
| **Median, one model for all products** | **48.0%** | -15% | **Chosen** |
| LightGBM, XGBoost, CatBoost instead of scikit-learn | 48.0%, 48.9%, 49.0% | -15%, -9%, -13% | No gain worth a new dependency |
| Random forest, trained directly | 49.4% | -6% | Worse |
| Linear median regression | 53.6% | -15% | Worse |
| Poisson, Tweedie, negative binomial regression | 62.1%, 61.6%, 60.6% | -1%, 0%, -25% | Much worse |
| Exponential smoothing | 56.8% | +3% | Best simple method |
| TSB, SBA, Croston for irregular demand | 57.1%, 58.6%, 61.1% | +5%, -3%, +8% | No better than smoothing |
| A model per demand pattern (smooth, erratic, intermittent, lumpy) | 48.4% | -14% | Worse than one model |
| Half own pattern, half global | 48.0% | -14% | No gain |
| Two-stage median (sells at all, then how much) | 48.2% | -13% | No gain |
| Regular demand only, bulk orders ignored | 47.9% | -25% | Same error, far more bias |
| **Regular demand plus chance times size of a bulk order** | 52.4% | 0% | Removes bias, costs 4 points |
| Forecast each week and add up | 50.3% | -33% | Worse |

**Bulk orders cannot be timed.** They are 14% to 21% of units. The model can say how often they happen, not when. Bulk orders were never removed from any score.

**Seasonal products** were not given their own model: with two years of data, each product has shown its season once or twice.

### Features

| Feature groups | Error |
| --- | ---: |
| All ten | 48.0% |
| **Chosen: without order sizes** | **48.0%** |
| Without trend | 47.6% |
| Without category, last year, geography, price or variation | 48.0% to 48.1% |
| Without customers or calendar | 48.3% |
| Without the recent sales level | 48.9% |
| Weekly sales and prices only, as on M5 | 48.6% |
| Only level, variation, trend and last year | 48.7% |

**What this shows.** No single group is essential, because the groups overlap. Recent sales level does most of the work. Customers, geography, prices and product categories together add about one point. Order sizes added nothing and were left out.

Leaving out the trend group instead would have scored slightly better. That was overlooked when the method was frozen. The gap is below the 1% that the rules ask for, and M5 had been opened by the time it was noticed, so the model was not changed.

[Permutation importance](results/forecast_v2/feature_importance.csv) agrees on the sales level. The most useful customer feature is the time since the largest customer last bought.

## 5. External test

The method and the rules were [written down](../evaluation/forecast_v2/PROTOCOL.md) and committed (`38781fe`) before the Walmart data was downloaded. The model learns from the new data, but its design, features and settings are those chosen on the wholesaler's data. Features about customers and countries do not exist there and were left out.

The comparison favours the old methods: the "strongest simple method" is the one that did best **on the test itself**.

| Difference in error (points) | Items | Items by state | UK wholesaler |
| --- | ---: | ---: | ---: |
| New median against strongest simple method | **-1.2** | **-1.3** | -5.7 |
| 95% interval, redrawing products | -1.5 to -0.9 | -1.5 to -1.1 | -6.8 to -4.5 |
| 95% interval, redrawing products and periods | -1.6 to -0.8 | -1.6 to -1.1 | -7.8 to -3.2 |
| Periods won | 3 of 3 | 3 of 3 | 3 of 3 |
| New median against original system | -2.1 | -2.2 | -12.3 |

Other measures on the external test, items:

| | MAE | RMSE | MASE | WAPE | Bias |
| --- | ---: | ---: | ---: | ---: | ---: |
| Original system (random forest) | 60.5 | 175.7 | 1.07 | 15.4% | -3.0% |
| Exponential smoothing | 56.9 | 161.7 | 1.07 | 14.5% | -3.1% |
| **New, median** | **52.2** | 147.3 | **1.00** | **13.3%** | -2.8% |
| New, expected demand | 53.3 | **137.5** | 1.01 | 13.6% | -3.5% |

The new model wins in every demand pattern and every volume group on M5. On the wholesaler's data it also wins in every period, but it misses the last weeks before Christmas by 25% in total, as the 13-week average does. Tables: [M5 items](results/forecast_v2/segments_m5_items.csv), [M5 states](results/forecast_v2/segments_m5_item_states.csv), [wholesaler](results/forecast_v2/segments_uci_test.csv).

**Changes after the data was opened.** The item result came from the frozen code without any change. The state level first ran out of memory. Loading was then made faster and fewer jobs ran at once. Nothing about the model changed. A later rerun of the settings table showed that a lower cap on extreme ratios (5 instead of 10) would have suited expected demand slightly better. It was not adopted.

## 6. Products, categories and the whole business

Errors cancel when products are added up, so totals always look better. **They are not product accuracy.** UK wholesaler, test period:

| Forecast | Product | Category | Business | Bias |
| --- | ---: | ---: | ---: | ---: |
| Original system | 57.3% | 18.9% | 7.2% | -2.5% |
| Median, products added up | 45.0% | 18.0% | 16.5% | -16.5% |
| Median, halfway to the total forecast (balanced) | 44.9% | 13.5% | 10.2% | -10.2% |
| Median, scaled to the total forecast | 45.7% | 10.1% | 3.9% | -3.4% |
| Expected demand, products added up | 47.9% | 16.4% | 9.1% | -6.3% |

Scaling to a forecast of the whole business repairs the bias at almost no cost here. In validation the same step raised the product error from 47.7% to 51.7%, so only the halfway version was adopted. On M5 the methods are equal.

## 7. What it could be worth (simulated)

> The datasets contain sales and prices, not costs. **Everything in this section is a simulation under assumed costs**: 40% margin, 25% yearly holding cost, 5% write-down of leftovers. It is not an observed saving.

Each method orders stock for four weeks, with safety stock learned from its own past errors.

| Cost of shortages and leftovers | UK wholesaler | Service level | Walmart items | Service level |
| --- | ---: | ---: | ---: | ---: |
| Original system | 194,528 | 88.7% | 227,480 | 97.5% |
| Strongest simple method | 174,277 | 87.0% | 236,518 | 97.3% |
| New, median | **149,651** | 92.0% | 207,462 | 97.7% |
| New, expected demand | 152,592 | 90.9% | **197,943** | 98.0% |

- **The new forecasts cut simulated stock cost** by 21% to 23% on the wholesaler's data and 9% to 13% on M5, against the original system.
- **Lower error does not always mean better decisions.** On M5, and on the wholesaler's validation periods, expected demand gives cheaper stock than the median although its error is higher. Ordering exactly the median without safety stock loses sales.
- **The best choice depends on the costs.** With high margins and cheap leftovers expected demand is cheapest everywhere, and at the item-by-state level the median even does worse than the original system. With low margins and costly leftovers the median and the balanced forecast do best. [All scenarios](results/forecast_v2/simulated_inventory.csv).

**Pricing recommendations.** Forecast errors of each method were applied to PricePilot's demo catalogue and prices were optimised again. With the original system's errors, 24% of recommended prices moved by more than 1%. With the new median it was 17%, with expected demand 22%. Forecast error mostly creates changes that should not have been made: 14.5% of products deserve a change if demand is known, and up to 24% get one. [Table](results/forecast_v2/simulated_pricing_stability.csv).

## 8. What failed

- Bulk orders, demand patterns, order sizes and the methods for irregular demand did not lower the error.
- No single forecast reaches both targets.
- The rush before Christmas is still underestimated on the wholesaler's data.
- The first impression that four feature groups were enough did not survive the final settings, where the full set won by just over 1%.

## 9. Limitations

- The wholesaler's data shaped the design, and its test period had been seen. Only M5 is independent evidence.
- M5 is a famous public dataset. This project had never used it, but general lessons from its competition, such as the strength of gradient boosting, are common knowledge.
- Both tests have three periods. The intervals over periods are therefore rough.
- Both datasets are retail or gift wholesale. Neither is automotive.
- No stock data: a week without sales may have been a week without stock.
- One Christmas is in the wholesaler's training data. No model can learn a yearly pattern well from that.
- XGBoost results change slightly with the number of processor threads.

## Reproduce it

The data files are not in the repository. [UCI Online Retail II](https://archive.ics.uci.edu/dataset/502/online+retail+ii) and [M5](https://doi.org/10.5281/zenodo.12636070) are both under CC BY 4.0.

```bash
python -m evaluation.forecast_v2.study validate online_retail_II.xlsx
python -m evaluation.forecast_v2.study experiments online_retail_II.xlsx
python -m evaluation.forecast_v2.study test online_retail_II.xlsx
python -m evaluation.forecast_v2.study external m5_folder
python -m evaluation.forecast_v2.analysis online_retail_II.xlsx m5_folder
python -m evaluation.forecast_v2.figures
```

The whole study takes about an hour on 16 cores and needs 16 GB of free memory. LightGBM and CatBoost are compared only if they are installed.

To use the model on other data:

```python
from pricepilot.forecasting.direct import DirectForecaster, history_features
```

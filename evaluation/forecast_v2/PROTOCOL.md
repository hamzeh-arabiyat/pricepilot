# Protocol: second-generation forecast

Written on 27 December 2026, after the audit and the rerun of the original baselines, and before any new model was built. The [original protocol](../PROTOCOL.md) and its results stay as they were published.

## Status of the data

Online Retail II has shaped earlier decisions, and its last 12 weeks have been scored many times. It is **development data**. Its test period is reported for comparison with the published numbers and proves nothing on its own. The proof is one run on a dataset that has not been opened: Walmart M5.

## Corrections to the original evaluation

1. A forecast sees a sale as sold until the day of its cancellation. The original removed cancelled sales in advance.
2. The products of a validation period are chosen with data from before that period. The original chose them once, at the start of the test, for all validation periods.
3. Only lines copied by the overlap of the two yearly sheets are dropped. The original also dropped repeated lines inside one invoice.

## What stays the same

The products of the test period, the horizon (the next four weeks), the outcome (units ordered and not cancelled in full within 30 days) and the main measure (WAPE of product totals over four weeks). Large orders, slow sellers and dying products are all scored.

## Rules for choosing

- Every choice (features, models, settings, blends) uses eight four-week validation periods that end where the test period starts. A model for a period is trained only on outcomes that were complete, and known, at its start.
- Settings are searched on the first four periods and compared on the last four, so the choice of settings is not scored on the data that made it.
- The score is the mean of the WAPE of the periods. A more complex method must be better by more than 1% of the score, otherwise the simpler one wins.
- Two forecasts are kept apart: the **median** forecast, which minimises absolute error, and the **expected demand**, which profit and stock calculations need. Both are reported with their bias.
- The test period is scored after the choice. It is not used to choose.

## The external test

After the freeze, feature logic, settings, model and selection rule are committed. Then M5 is downloaded and scored **once**, with rules written in advance:

- Unit of analysis: item, summed over all stores (the counterpart of a product here), in Monday-to-Sunday weeks. Item by state is reported as a second level.
- Test: the last 12 complete weeks of the published data, as three four-week periods. Products qualify by the same rule (first sold a year earlier, sold in at least 26 weeks and in the last 13).
- Features that need customers or countries do not exist there and are left out, never guessed.
- Success means a lower four-week WAPE than the strongest simple baseline, with a 95% interval of the paired difference that excludes zero. The simple baselines are the 13-week average, last year's sales, the seasonal average, exponential smoothing, SBA and TSB.
- The result is published whatever it is.

## Targets

WAPE below 45% and total bias within 5% are hopes, not requirements. If they are missed, the report says so.

## The frozen method

Frozen on 27 December 2026, after the validation work and before the test period was scored with the new model and before M5 was downloaded. The commit that adds this section is the freeze.

**Model.** `pricepilot.forecasting.direct.DirectForecaster` with its default settings: gradient-boosted trees (scikit-learn) that forecast the four-week total directly, as a ratio to the product's recent level. Training rows come from every second week of the last two years, each with the features of its own date.

| Forecast | What it is | Use |
|---|---|---|
| **median** (main) | Trained on absolute error | The WAPE comparison |
| balanced | The median, moved halfway to a separate forecast of the whole business | When totals must also be right |
| expected demand | Chance of any sale times the expected amount, with extreme ratios capped at 10 | Stock, revenue and profit |

**Features.** Nine of the ten groups on UCI. The tenth, order sizes, made no difference on the validation periods. On M5 the seven groups that need weekly data only; there are no customers, countries or orders in it.

**Baselines.** The simple forecasts in `experiments.baselines`. The new model is compared with whichever of them turns out **best on the test itself**, which favours the baseline. The seven original models run as well, on at most 156 weeks of history. "The original system" is the one that the original 1% rule picks from the validation periods.

**M5 details.** Weeks run Monday to Sunday and only complete weeks count. The category is the department. The price is the average over stores. Validation periods on M5 are used to pick the original model, never to change the new one.

**Uncertainty.** `scoring.compare`: 2,000 redraws of products, and a second interval that also redraws periods. Three test periods are few, so the second interval is wide by nature.

**One run.** Program errors that stop the run may be fixed, and every fix is listed in the report. Nothing about the model, the features, the settings or the products may change after M5 is opened.

# Econometric methodology

The aim is one number per product: the percentage change in units when price rises 1%. The [notebook](../notebooks/price_elasticity.ipynb) walks through the same steps with charts.

## Why the obvious regression fails

Regressing log units on log price across the full dataset gives an elasticity of **-0.22**. The true average in the simulator is **-2.72**. Taken literally, -0.22 says every price should rise without limit. Four problems cause the gap:

| Problem | What happens here | Remedy |
| --- | --- | --- |
| Omitted variables | Expensive products differ from cheap ones in ways that also affect sales | Product-by-region fixed effects |
| Common shocks | Prices and demand both move with the season | Category-by-region-by-week fixed effects |
| Selection | Taking logs drops every week with zero sales, which are often the high-price weeks | Poisson regression, which keeps zeros |
| Endogeneity | Managers raise prices when they see strong demand, so price reacts to demand as well as the reverse | Supplier cost as an instrument |

## The model

For product *i*, region *r* and week *t*:

```
E[units_irt] = exp( b_c log(price_it) + g log(competitor_it) + d promo_it + r v_it + a_ir + s_crt )
```

- `b_c` is the own-price elasticity of category *c*.
- `a_ir` is a fixed effect for each product in each region.
- `s_crt` is a fixed effect for each category, region and week.
- `v_it` is the residual from the first stage below.

This is Poisson pseudo-maximum likelihood. It needs only the conditional mean to be right. The counts do not have to follow a Poisson distribution, and they do not: dispersion is 1.39. Standard errors are clustered by product.

### Step 1: the instrument

List price is regressed on landed cost, cost five weeks earlier and the controls. Cost moves price (elasticity of about 1.03, F = 2,982) and should not affect demand directly. The residual is the part of price that cost and the controls do not explain, including managers' reactions to demand. Adding it to the demand model absorbs that reaction. This is the control-function form of instrumental variables, and it suits nonlinear models better than two-stage least squares.

### Step 2: each product's own slope

The shared controls are held fixed and each product gets its own price slope. Many products changed price only a few times, so these raw slopes are noisy: their typical error against the truth is 0.92.

### Step 3: partial pooling

Each noisy slope is pulled towards its category average. The pull is stronger when the product's own evidence is weaker:

```
final = w x own slope + (1 - w) x category mean,   w = between-product variance / (between-product variance + own variance)
```

The typical error falls from 0.92 to 0.41.

### Step 4: reliability

| Label | Rule | Products |
| --- | --- | --- |
| High | Standard error at most 0.40 and at least 45% weight on own data | 330 |
| Medium | Everything else | 561 |
| Low | Under 26 weeks of data, under 3% price variation, a non-negative own slope, under 15% weight on own data, or an interval that reaches above -0.6 | 109 |

Products whose own price barely moved fall back to the category estimate. Low-reliability products are never priced automatically.

## Results

| Specification | Elasticity | Comment |
| --- | --- | --- |
| Log-log OLS, no controls | -0.22 | Compares unlike products |
| Log-log OLS with fixed effects | -1.21 | Still drops zero weeks |
| Poisson with fixed effects | -1.94 | Still endogenous |
| **Poisson with cost instrument** | **-2.65** (95% interval -2.81 to -2.46) | Used for pricing |
| Truth in the simulator | -2.72 | Seen only after estimation |

Against the true product-level values: correlation 0.80, bias +0.09, and the stated 95% intervals contain the truth 93.4% of the time. The intervals are therefore slightly too narrow.

## How wide is the interval, really?

The usual interval clusters by product and takes the first stage as given. That would be -2.78 to -2.51. Both choices are optimistic: cost shocks hit all products of a supplier together, and the first stage is itself an estimate. Training therefore repeats both stages on 200 resamples of the 24 suppliers. The standard error rises from 0.071 to 0.091, and the interval becomes **-2.81 to -2.46**. The table, the dashboard and the executive report all quote this one. It still contains the truth and excludes every simpler specification.

The category and product intervals still treat products as independent, so they remain somewhat too narrow.

Leaving out promotion weeks changes the estimate only from -2.65 to -2.67, so temporary discounts do not drive it. Reproduce the interval with `uv run --no-sync python scripts/elasticity_bootstrap.py`.

## Assumptions

1. **Exclusion.** Supplier cost affects demand only through our price. This fails if competitors' costs rise together with ours and raise their prices. The model controls for competitor price to reduce that risk.
2. **Relevance.** Cost must move price. The first-stage F of 2,982 supports this.
3. **Constant elasticity.** The response is the same percentage at every price. This is reasonable for changes of up to 10%, and the optimizer does not go beyond that. The backtest also tests linear and kinked demand.
4. **Shared controls.** The promotion and competitor effects are the same in every category. One category has too few products to estimate them separately.
5. **No lasting effects.** Customers do not stockpile, form habits or leave for good.

## Stockouts

A week with no sales and no stock says nothing about demand. A week with no sales and full shelves does. Weeks in which a product ran out are flagged from the inventory table and dropped from estimation. This is imperfect: weeks of high demand run out more often, so dropping them removes some of the best weeks.

## Association and causation

Forecast feature importance is association. The elasticity is given a causal reading only under the assumptions above. In a real company those assumptions cannot be fully tested, and a randomized price test is the proper check.

## One honest caveat about method

During development, the hidden truth helped to find mistakes in early specifications, such as a competitor average that moved whenever one quote was missing. A real analyst has no answer key. The final model uses only observable data, but part of its accuracy comes from having been debugged against one.

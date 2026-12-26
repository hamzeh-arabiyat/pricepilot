# Pricing optimization

The engine lives in `src/pricepilot/optimization`. It recommends prices; it never applies them.

## What it maximizes

For each product and candidate price over the next four weeks:

```
contribution = (price x price realization - unit cost - variable cost) x units sold
units sold   = min( forecast x (price / current price) ^ elasticity,  available stock )
```

*Price realization* is the share of list price that customers actually pay after their own discounts, measured in weeks without a promotion. Without it, wholesale discounts would make every product look more profitable than it is.

## Steps

1. **Bounds.** All limits on a product are combined into one permitted price range, and the engine remembers which limit sets each end.
2. **Candidates.** About 40 prices across the range, rounded to .99 endings (.49 is also allowed under $20). A price keeps its exact value when rounding would break a limit.
3. **Uncertainty.** The engine draws 200 versions of the elasticity and the demand level, and computes contribution for each candidate in each version.
4. **Risk adjustment.** The score is the average gain minus a quarter of its standard deviation. An uncertain gain counts for less than a sure one.
5. **Evidence test.** A change must move price by at least 1%, gain at least 0.5%, and have at least a 70% chance of increasing contribution. Otherwise the price stays.
6. **Portfolio limits.** The volume floor is 97% of the units expected if every product sold at its *usual margin* at today's cost. If the chosen prices together break it, prices are picked jointly with a penalty on lost units. If there is also a limit on the number of changes, the problem is solved as a mixed-integer program.
7. **Label.** Each product gets an action, confidence, risk, the limit that stopped it moving further, and a sentence of explanation.

## Default limits

| Setting | Default | Reason |
| --- | --- | --- |
| `max_increase`, `max_decrease` | 10% | The elasticity is only trustworthy near prices that were tried |
| `min_contribution_margin` | 8% | No product should sell at nearly nothing |
| `max_premium_to_competitors` | 20% | Protects price perception |
| `max_discount_to_competitors` | 25% | Avoids starting price wars |
| `price_support_margin` | 5% | Stay close to the range seen in the past year |
| `min_portfolio_volume` | 97% of units at usual margins | Profit alone would trade away more volume than most distributors accept |
| `min_probability_of_gain` | 70% | Weak evidence leaves the price alone |
| `max_price_changes` | none | Set it when the team can only handle a certain number each week |

A product already outside the competitor band is not forced back into it. It may stay or move closer.

**Cost increases can always be passed on.** A product's *usual price* is the one that earns its median gross margin of the past year at today's cost. The past-price range and the competitor premium never stop a price below that point, because restoring a margin is not an experiment. The 10% change limit still applies. An earlier version lacked this rule and lost badly when costs jumped: see [where PricePilot loses](model_evaluation.md#where-pricepilot-loses).

## Objectives

`profit` is the default. `revenue`, `volume`, `reduce_inventory` and `competitive` may give up at most 5% of a product's contribution (`profit_tolerance`).

## The four actions

- **Increase** or **decrease**: the change passed every test and waits for approval.
- **Maintain**: no permitted change is worth making. This is the most common answer (613 of 1,000 products).
- **Manual review**: a person must decide, because the elasticity is unreliable, the data is thin or stale, the product sells below cost, the limits conflict, or the gain is attractive but not likely enough.

Items in manual review are assumed to keep today's price when portfolio totals are calculated.

## A worked example

BRK-0043, a ceramic brake pad set, sells for $69.99. Competitors average $73.25 and the estimated elasticity is -2.18.

- With constant elasticity *e*, the profit-maximizing margin is `1 / |e|`, so -2.18 implies 46% of the net price. The product earns 31%, so the engine looks upwards.
- The increase limit would allow $76.99, but the volume floor is shared by the whole catalogue. The last two dollars here cost more units than they are worth elsewhere, so the engine stops at $74.99.
- That 7.1% increase should cut units by 13.9%. The higher margin on the remaining units is worth more than the lost ones: +$105 over four weeks, with a 90% range of +$38 to +$188.

## Why most changes are increases

208 increases and 57 decreases look one-sided, and a reviewer should ask why. The past pricing rule in the simulator is cost-plus, and it left the average product below its profit-maximizing price. The volume floor limits how much of that gap the engine may close. In a different market the split would differ.

## Known simplifications

- Products are priced independently, apart from the shared limits. Cannibalization between similar products and add-on sales are not modeled.
- The horizon is four weeks. Long-term customer loss is represented only by the volume floor.
- Competitor reactions are not predicted. The backtest tests one scenario in which rivals copy half of each move.

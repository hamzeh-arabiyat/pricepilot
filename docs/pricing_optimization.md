# Pricing optimization

The engine lives in `src/pricepilot/optimization`. It recommends prices; it never applies them.

## What it maximizes

For each product and candidate price over the next four weeks:

```
net price    = price x price realization
contribution = (net price - refunds - payment fee - unit cost - variable cost) x units sold - cost of the change
units sold   = min( forecast x (price / current price) ^ elasticity,  available stock )
```

*Price realization* is the share of list price that customers actually pay after their own discounts, measured in weeks without a promotion. Without it, wholesale discounts would make every product look more profitable than it is. Refunds use each product's own return rate. The payment fee (2.5%) and the cost of changing a price ($5) are settings.

## Steps

1. **Bounds.** All limits on a product are combined into one permitted price range, and the engine remembers which limit sets each end.
2. **Candidates.** 41 prices across the range, rounded to .99 endings (.49 is also allowed under $20), today's price, and the price that passes on a cost increase.
3. **Uncertainty.** The engine draws 200 versions of the elasticity and the demand level, and computes contribution for each candidate in each version.
4. **Risk adjustment.** The score is the average gain minus a quarter of its standard deviation. An uncertain gain counts for less than a sure one.
5. **Evidence test.** A change must move price by at least 1%, gain at least 0.5% and $10, and have at least a 70% chance of increasing contribution. A cut needs 85%, because cuts are chosen where price sensitivity looks highest, which is also where it is most often overestimated. Otherwise the price stays.
6. **Cost pass-through.** When the evidence supports no price but supplier cost has risen by 3% or more since the price was set, the engine proposes adding the missing dollars, within the same limits. A person approves it like any other change.
7. **Portfolio limits.** The volume floor is 97% of the volume expected if every product sold at its *usual margin* at today's cost. Units are valued at today's prices, so a $300 tire does not count the same as a $7 filter. If the chosen prices together break the floor, prices are picked jointly with a penalty on lost volume. If there is also a limit on the number of changes, the problem is solved as a mixed-integer program.
8. **Explain.** Each product gets an action, confidence, risk, the limit that stopped it moving further, a sentence of reasoning and the condition under which the advice would lose money. For a price that stays, confidence is the reliability of the elasticity.

## Default limits

| Setting | Default | Reason |
| --- | --- | --- |
| `max_increase`, `max_decrease` | 10% | The elasticity is only trustworthy near prices that were tried |
| `min_contribution_margin` | 8% | No product should sell at nearly nothing |
| `max_premium_to_competitors` | 20% | Protects price perception |
| `max_discount_to_competitors` | 25% | Avoids starting price wars |
| `price_support_margin` | 5% | Stay close to the range seen in the past year |
| `min_portfolio_volume` | 97% of volume at usual margins | Profit alone would trade away more volume than most distributors accept |
| `min_probability_of_gain`, `min_probability_for_cuts` | 70%, 85% | Weak evidence leaves the price alone |
| `min_gain_dollars`, `repricing_cost` | $10, $5 | A change must be worth the work |
| `pass_through_trigger` | 3% | Smaller cost increases wait |
| `price_floor` (per product) | none | A minimum advertised price from the products file |
| `max_price_changes` | none | Set it when the team can only handle a certain number each week |

A product already outside the competitor band is not forced back into it. It may stay or move closer.

**Past prices and rivals never block a cost increase.** A product's *usual price* is the one that earns its median gross margin of the past year at today's cost. The past-price range and the competitor premium never stop a price below that point, because restoring a margin is not an experiment. The 10% change limit still applies. Even so, sudden cost jumps are the weakest case: see [where PricePilot loses](model_evaluation.md#where-pricepilot-loses).

## Objectives

`profit` is the default. `revenue`, `volume`, `reduce_inventory` and `competitive` may give up at most 5% of a product's contribution (`profit_tolerance`).

## The four actions

- **Increase** or **decrease**: the change passed every test and waits for approval.
- **Maintain**: no permitted change is worth making. This is the most common answer (863 of 1,000 products). For 227 of them a change looked worthwhile but would have broken the volume floor, and the text says so.
- **Manual review** (41 products): a person must decide, because the elasticity is unreliable, the data is thin or stale, the product sells below cost, the limits conflict, or the gain is attractive but not likely enough. Where limits conflict, for example when a product sells at a loss and needs more than a 10% increase, the list names both limits and shows the largest permitted step. A reviewer may approve a price that is still below cost only if it raises today's price.

Items in manual review are assumed to keep today's price when portfolio totals are calculated.

## A worked example

ELC-0049, an alternator, sells for $248.99. Competitors average $275.25 and the estimated elasticity is -2.09.

- With constant elasticity *e*, the profit-maximizing contribution margin is `1 / |e|`, so -2.09 implies 48% of the net price. The product earns 20%, so the engine looks upwards.
- The increase limit allows at most $273.88. The nearest .99 ending below it is $272.99, an increase of 9.6%.
- Units should fall 17.1%, from 141 to 116. Margin rises from 19.9% to 25.4%, which is worth more than the lost units: +$1,067 of contribution over four weeks, with a 90% range of +$535 to +$1,725. Revenue falls by $3,067.
- **When this fails:** if customers are more price sensitive than -3.7, the change loses money.

## Why most changes are increases

85 increases and 11 decreases look one-sided, and a reviewer should ask why. The past pricing rule in the simulator is cost-plus, and it left the average product below its profit-maximizing price. Raising every price by 5% would earn even more there. That is a property of the simulated market, not advice: in the [unfamiliar markets](model_evaluation.md#4-unfamiliar-markets) the same reasoning did not pay. The volume floor limits how much of the gap the engine may close, and cuts need stronger evidence.

## Known simplifications

- Products are priced independently, apart from the shared limits. Cannibalization between similar products and add-on sales are not modeled.
- The horizon is four weeks. Long-term customer loss is represented only by the volume floor.
- Competitor reactions are not predicted. The backtest tests one scenario in which rivals copy half of each move.

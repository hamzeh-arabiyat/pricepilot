# Limitations

Read this before quoting any result.

## The most important one

**The pricing gain did not hold up in unfamiliar markets.** In the project's own simulator PricePilot earns more than existing pricing. In six sealed markets, written by a separate AI agent that never saw the engine, it beat the present managers in one, and there only by making fewer price changes. About 6% of the gain it projected in its first round appeared. The five losses were small, between -0.1% and -0.9%. See [the full table](model_evaluation.md#4-unfamiliar-markets). Treat projected gains as ideas to test, not as money.

## The data

- No figure describes a real company. Simulated profit is not evidence of real profit.
- The simulator and the model share assumptions: constant elasticity, prices set by cost-plus with random variation, and customers who never leave for good.
- Real sales were used to test forecasts only. No public dataset with prices, costs, stock and competitor prices was found.

## Elasticity

- **Every important rival must be observed.** With two of five rivals observed, the average error rises to +0.32 and coverage of the 95% interval falls from 95% to 83%.
- Supplier cost is a valid instrument only if it affects sales through our price alone. In the simulator this is true by construction. In a company it must be argued for.
- The interval of the average missed the truth in 2 of 12 freshly generated markets. Tires are underestimated by about 0.25.
- 103 of 1,000 products have low reliability.
- Hidden truth was used during development to find specification errors. A real analyst could not do that.

## Forecast

- On real sales, the error of four-week totals was 57%, and no method clearly beat a 13-week average.
- Demand ranges are slightly too narrow: the 90% range held 88% of totals here and 84% on real sales.
- Ranges belong to single products. Adding them up overstates the range of a portfolio.
- The horizon is four weeks.

## Pricing

- **Cost shocks.** When costs jump 15% at once, PricePilot earns 5.2% less than existing pricing while plain cost-plus earns 1.2% more. Use cost-plus in the first weeks.
- **Product-level estimates add little.** One elasticity for all products earns more in the main simulated market (+2.7% against +2.1%) and less in five others (+2.8% against +3.2% on average).
- **Price cuts are less trustworthy than increases.** In tests of an earlier version, cuts delivered 51% to 67% of their projection, increases 93% to 104%.
- Products are priced one by one. Substitutes, bundles and basket effects are ignored, and the reviewer must watch for two brands of one part moving in opposite directions.
- Long-term loss of customers is represented only by the volume floor.
- Competitors are assumed not to react.
- The 24-week backtest refits its models on the price history of the managers, not on its own. Doing the latter lowered the gain by about 0.3 points in a test. The unfamiliar markets do it the strict way.

## Software

- No user accounts or single sign-on. The name on an approval is typed, not verified.
- The live Claude path is tested with recorded responses only. Slack delivery and a hosted deployment have not been tried.
- One known advisory, CVE-2026-137940 in Pillow, has no fixed release yet. Pillow is used only by the chart and PDF libraries on images the project creates itself.

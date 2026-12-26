# Business case

## The company

The project models a fictional US distributor of automotive and motorcycle parts. It sells 1,000 products in ten categories to retail and wholesale customers across four regions, against five competitors. Every name and number is synthetic.

## The problem

Distributors of this kind usually price with cost-plus rules and spreadsheets. That creates four problems:

1. **Prices ignore demand.** The same markup is applied to a brake hose nobody shops around for and a tire everyone compares.
2. **Cost changes reach prices late or not at all.** In the synthetic data, 122 products had a cost increase of more than 3% that their prices have passed on by less than half.
3. **Competitor moves are noticed by accident.** The final week of the feed holds 270 notable competitor moves, and 192 of them need a person to look.
4. **Nobody can say what a price change is worth.** Without an estimate of price sensitivity, every discussion is opinion.

## The decision the tool supports

Each week a pricing manager must choose which of 1,000 prices to change, by how much, and which to leave alone. PricePilot gives that person:

| Question | Where it is answered |
| --- | --- |
| How is the business doing, and why did margin move? | Executive Overview |
| Which prices should change, and what is each change worth? | Pricing Intelligence |
| What did competitors do, and does it matter? | Competitor Intelligence |
| How sensitive are customers, and how sure are we? | Demand and Elasticity |
| What happens if costs rise or a rival cuts prices? | Scenario Simulator |
| Can I ask in plain English? | Pricing Assistant |
| Can I trust the models? | Model Performance and Governance |

The tool never changes a price. A person approves or rejects each recommendation, and an append-only table records who decided and why.

## Objective

The default objective is **contribution profit**: net revenue minus landed cost, variable cost (freight, picking, packing), payment fees and the cost of returns. Revenue is a poor objective, because a business can always buy revenue with margin. Management can switch to revenue, volume, inventory reduction or competitive position, and the engine then limits how much profit it will give up to get there.

Volume still matters: suppliers give rebates for it, and lost customers rarely come back. By default the engine must keep total volume, valued at today's prices, within 3% of what the usual margins would sell. Removing that floor raises simulated profit further but costs about 8% of units. That is a management decision, so it is a setting.

## What success would look like in a real company

Higher contribution per product than a randomly chosen comparison group, after refunds and the cost of changing prices. Nothing less proves it. In [unfamiliar test markets](model_evaluation.md#4-unfamiliar-markets) the engine's projected gains mostly did not appear, so a real company should start in shadow mode and stop early if the evidence is missing. The [pilot plan](pilot_plan.md) sets out stages, measures and stopping rules.

What can help from the first week, without any model being right: finding the products whose cost rose while the price stood still, promotions that lost money, sales below cost, and competitor moves that matter.

## Costs and risks

| Risk | Control in the project |
| --- | --- |
| Elasticities are wrong | Reliability labels, shrinkage, a 10% change limit, a break-even elasticity on every change, stress tests |
| Bad competitor data triggers bad prices | Validation quarantines implausible quotes; stale or thin data forces manual review |
| Profit gains hide volume loss | Portfolio volume floor; the units effect is shown beside every profit figure |
| AI invents numbers | The assistant can only use figures returned by approved functions, and each answer is checked |
| Nobody is accountable | Human approval with an append-only audit trail |

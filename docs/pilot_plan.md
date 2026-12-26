# Pilot plan

## Is it ready?

| Level | Meaning | Status |
| --- | --- | --- |
| 1. Demonstration-ready | Installs cleanly, runs end to end, is tested and documented | **Yes** |
| 2. Research-validated | The benefit has held up in independent tests | **Forecasts partly, pricing no.** Forecasts were tested on real sales. The pricing gain appeared in only [one of six sealed test markets](model_evaluation.md#4-unfamiliar-markets), and there only by saving needless price changes |
| 3. Pilot-ready | Safe and useful in a real company under supervision | **In shadow mode only.** It may run beside the pricing team. It should not set prices yet |
| 4. Production-ready | Can be relied on for daily decisions | **No.** It has no single sign-on, no record of real use and no evidence of real gain |

The plan below is therefore built to find out *whether* PricePilot adds value, and to stop cheaply if it does not.

## What the company needs

| Input | Minimum | Better |
| --- | --- | --- |
| Order lines with price paid | 26 weeks | 2 years or more |
| Purchase costs with dates | Current cost | Every change over 2 years |
| List prices with dates | Can be inferred from sales | Full history |
| Stock counts | Optional | Weekly |
| Competitor prices | Optional | All important rivals, weekly |
| People | One pricing owner, half a day a week | Also a finance contact |

Costs that never changed, or changed only when prices did, leave price sensitivity unknown. The import shows this before any model runs. See [data onboarding](data_onboarding.md).

## Stages

**0. Data check (1 to 2 weeks).** Import with `--check-only`, fix the reported problems and import. Finance reconciles revenue and contribution for one closed quarter against the accounts. *Go on only if they agree within 1%.*

**1. Calibration (1 week).** Train on all but the last 12 weeks. Compare the forecast with a 13-week average. Review the elasticities with someone who knows the products. *Go on only if the forecast is no worse than the average and the elasticities look sensible to that person.*

**2. Shadow mode (8 weeks).** PricePilot recommends every four weeks and nobody follows it on purpose. The team records what it would have done and why. Afterwards, compare predicted with actual units for products whose price the team changed anyway. *Go on only if actual sales fall inside the 90% range at least 80% of the time and the pricing owner would sign at least half of the recommendations.*

**3. Randomized test (12 to 16 weeks).** This is the only step that can show real value.

- Take the recommendations the pricing owner is willing to approve. Pair products of similar category, price and volume, and flip a coin in each pair: one gets the new price, the other keeps the present process.
- Keep substitutes in the same arm. Otherwise customers who switch between two brands of the same part count twice.
- Write down before the start: the main measure (contribution per product per week after refunds and the cost of changes), the length, and the number of pairs. Weekly sales of one product are noisy, so work out from your own data how many pairs are needed to detect a 2% difference. If the answer is more products than you have, test for longer or do not claim a result.
- Analyze by assigned arm, whether or not the price was actually changed.

**4. Gradual use.** If the interval of the measured gain lies above zero, extend to the next category. Keep 10% of products as a permanent comparison group.

## Success, warning and stop

| | Rule |
| --- | --- |
| Success | Contribution of the test arm is higher and the 95% interval excludes zero |
| Warning | Units of the test arm fall more than 3% below plan, or customer complaints about price double |
| Stop and restore old prices | Contribution of the test arm is more than 2% lower after 6 weeks, or a pricing error reaches customers |
| No result | The interval includes zero at the end. Say so, and do not roll out |

Old prices are in the approval export, so going back means loading one file.

## Weekly routine

1. Import the week's data and read the data quality report.
2. Check `health` of the forecast refresh.
3. Review and decide on recommendations. Clear manual reviews first when costs have moved.
4. Export the approved prices and load them into the company's own system. PricePilot never does this itself.
5. Once a month: look at the realized gain of approved changes against similar unchanged products, next to the noise that is normal for the category (`pricepilot query recommendation_performance`), and let finance reconcile the totals.
6. Once a quarter: retrain, and compare elasticities with the previous run.

## Why insist on a randomized test

In the sealed test markets, PricePilot projected a gain of $3,260 in its first round and lost $222. A before-and-after comparison would have hidden that, because season, costs and competitors move at the same time. A coin flip removes those explanations.

It also fixes the weakest part of the tool. Given the true price sensitivities, the same engine met the success rule in four of the six sealed markets instead of one ([diagnosis](model_evaluation.md#why-it-failed)). Random price changes are the most reliable way to measure those sensitivities.

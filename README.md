# PricePilot

[![CI](https://github.com/hamzeh-arabiyat/pricepilot/actions/workflows/ci.yml/badge.svg)](https://github.com/hamzeh-arabiyat/pricepilot/actions/workflows/ci.yml)

**Which of 1,000 prices should we change this week, by how much, and how sure are we?** PricePilot helps a small parts distributor answer that. It estimates how customers react to price, forecasts demand, and proposes prices within limits that management sets. A person approves every change.

PricePilot was evaluated using 1.07 million historical retail order lines and six independent simulated markets. The evaluation identified where pricing optimization adds value, where simpler strategies perform better, and how uncertainty in price sensitivity affects profitability. All results, including unsuccessful experiments, are published below.

> The demo company is fictional and its data is simulated. No profit figure here is a real business outcome.

![Pricing Intelligence page](assets/screenshots/pricing_intelligence.png)

## What it does

| Question of a pricing manager | Answer in PricePilot |
| --- | --- |
| Why did revenue and margin change? | Price, volume, mix and cost bridges in SQL |
| Which prices need attention? | A ranked list with the expected gain, its range, the reason, and what would make the advice wrong |
| What are competitors doing? | Price index by category, and alerts for moves that matter |
| What if costs rise 10%? | Scenario simulator and a rule-based assistant in plain English |
| Can I use my own data? | [Import](docs/data_onboarding.md) from CSV, Excel or PostgreSQL, with checks, preview and undo |
| What do I take to the meeting? | An [executive PDF](docs/executive_report.pdf) and an Excel workbook with live formulas |

## Results

**1. In its own simulator, it works.** 24 weeks, 1,000 products, 20 random seeds, against the managers' own pricing rule.

| Strategy | Contribution | Units | Revenue |
| --- | ---: | ---: | ---: |
| Existing pricing | baseline | baseline | baseline |
| Cost-plus | +0.1% | +1.7% | +1.7% |
| Cost-plus and 5% higher | +4.4% | -10.3% | -5.5% |
| Competitor matching | -10.4% | +19.8% | +13.7% |
| Fixed margin | 0.0% | +2.8% | -0.2% |
| Rule-based | -2.7% | +7.3% | +5.7% |
| One elasticity for all | +2.7% | -2.7% | -1.4% |
| **PricePilot** | **+2.1%** | **-1.1%** | **-0.2%** |
| *Same engine with perfect information* | *+4.2%* | *-1.5%* | *+0.4%* |

Of the +2.1%, 0.4 points come from making fewer price changes, at $5 each. Across five other markets from the same simulator the gain was +1.9% to +3.8%. The strategy "5% higher" looks best because simulated customers never leave for good. It is not advice.

**2. In markets it had never seen, it mostly does not.** A separate AI agent that never saw the engine wrote six markets with different customer behavior, and they were sealed. The engine was frozen, then ran once.

| Sealed market | PricePilot | Share of runs better | Cost-plus | No price changes |
| --- | ---: | ---: | ---: | ---: |
| Settled local trade | -0.3% | 7% | -0.2% | -0.1% |
| Garage accounts and walk-in customers | -0.3% | 40% | -0.3% | -0.3% |
| Online price comparison | -0.2% | 40% | -0.4% | -0.6% |
| Supply disruption and inflation | -0.1% | 33% | -0.9% | +0.1% |
| Competing variants, new products, changing taste | -0.9% | 13% | -0.5% | -0.2% |
| Slow-moving specialist parts | **+2.8%** | 100% | +1.0% | +2.8% |

It met the success rule set beforehand in one market of six. Even there the gain came from making 9 price changes instead of 805, not from better prices. Changing nothing was as good overall, and **none** of the gain it first projected appeared. The losses were small, because it changes few prices.

**Why?** The runs were repeated with the true price sensitivities given to the engine. It then met the rule in four markets of six and earned +1.5% on average instead of +0.2%. The pricing logic carries over. Measuring price sensitivity from past sales is the weak point, and a [randomized price test](docs/pilot_plan.md) is the remedy. This is why the [pilot plan](docs/pilot_plan.md) allows shadow mode only.

**3. The parts were tested separately.**

| Part | Result |
| --- | --- |
| Price sensitivity | Average **-2.71** (95% interval -2.87 to -2.53) against a true -2.72 in the simulator. A standard regression says -1.25 |
| Forecast, simulated company | **22.0%** error on four-week totals. Last year's sales: 36.9%. A perfect model: 14.9% |
| Forecast, [real sales](docs/forecasting.md#results-on-real-sales) of a UK wholesaler | **56.6%** error. A 13-week average has 56.2% but misses the Christmas peak by 26%, this model by 6% |
| Newer forecast model ([research](docs/forecasting_research.md), not used for prices yet) | **13.3%** error on Walmart data it had never seen. The best simple method has 14.5%, the original system 15.4% |
| Sudden 15% cost jump | **-5.2%**, while plain cost-plus earns +1.2% |

All scenarios, losses and corrections: [model evaluation](docs/model_evaluation.md).

## Quick start

You need [uv](https://docs.astral.sh/uv/). No Docker, database, API key or account is required.

```bash
git clone https://github.com/hamzeh-arabiyat/pricepilot.git
cd pricepilot
```

**Windows (PowerShell)**

```powershell
.\scripts\tasks.ps1 setup
.\scripts\tasks.ps1 demo
.\scripts\tasks.ps1 run
```

**macOS and Linux**

```bash
make setup
make demo
make run
```

Then open http://localhost:8501 for the dashboard and http://localhost:8000/docs for the API.

`demo` builds a 120-product market in two to three minutes. `full` builds the 1,000-product market behind the first results table in about eight minutes. Both use a private PostgreSQL server that the project starts for you.

To look at the full results without building anything, run `setup`, then:

```powershell
$env:PRICEPILOT_STORE = "snapshot"; uv run --no-sync streamlit run dashboard/app.py
```

With Docker, use `docker compose up --build`. See [deployment](docs/deployment.md) for Windows tips, Docker and hosting a read-only demo.

## How it works

```mermaid
flowchart LR
    A[Synthetic market<br/>678,047 order lines] --> B[(PostgreSQL)]
    O[Your files<br/>CSV, Excel, PostgreSQL] -->|checked import| B
    B --> C[Elasticity<br/>how demand reacts]
    B --> D[Forecast<br/>how much demand]
    C --> E[Optimizer<br/>limits and evidence tests]
    D --> E
    E --> F[Person approves<br/>or rejects]
    E --> G[Dashboard, API, assistant,<br/>Excel, PDF, n8n]
    A -.->|hidden truth| H[Evaluation only]
    C -.-> H
    E -.-> H
```

1. **Elasticity.** Poisson regression with fixed effects, supplier cost as an instrument, and shrinkage for products with little price history. [Method](docs/econometric_methodology.md)
2. **Forecast.** Seven models compared on time-ordered splits. A regularized Poisson regression did as well as XGBoost and is simpler, so it was chosen. [Method and real-data test](docs/forecasting.md)
3. **Optimizer.** Tests about 40 prices per product under 200 versions of demand, within limits on price change, margin, competitor gap and total volume. It counts refunds, payment fees and the cost of changing a price. Weak evidence leaves the price alone or sends it to a person, so "keep the price" is the most common answer. [Method](docs/pricing_optimization.md)
4. **Assistant.** Offline, fixed rules read the question, combine conditions, and ask back when it is unclear. No AI model is involved. With your own key it can use Claude, which may only call the same read-only functions, and figures that are not in their results are rejected. A figure repeated from the question is marked as such.

Models and optimizer code cannot import the simulator's hidden parameters. A test enforces it.

## Business SQL

Twenty-one queries in [`sql/queries`](sql/queries) answer questions such as "did revenue change because of price, volume or mix?" Run one from the terminal, or leave out the name to list them:

```powershell
uv run --no-sync pricepilot query price_volume_mix
```

## Screenshots

| | |
| --- | --- |
| ![Executive Overview](assets/screenshots/executive_overview.png) | ![Demand and Elasticity](assets/screenshots/demand_elasticity.png) |
| ![Competitor Intelligence](assets/screenshots/competitor_intelligence.png) | ![Scenario Simulator](assets/screenshots/scenario_simulator.png) |
| ![Pricing Assistant](assets/screenshots/pricing_assistant.png) | ![Model Performance and Governance](assets/screenshots/governance.png) |

## API

Reading needs no key. Endpoints that write need `X-API-Key`, and stay off until you set `PRICEPILOT_API_KEY`.

```bash
curl "http://localhost:8000/recommendations?action=increase&limit=1"
```

```json
{
  "total": 85, "limit": 1, "offset": 0,
  "items": [{
    "sku": "ELC-0049", "action": "increase", "status": "pending",
    "current_price": 248.99, "recommended_price": 272.99,
    "elasticity": -2.09, "breakeven_elasticity": -3.66,
    "profit_impact": 1066.51, "profit_impact_low": 535.04, "profit_impact_high": 1724.77,
    "confidence": "high", "risk": "medium",
    "binding_constraints": ["maximum increase"]
  }]
}
```

The example is shortened and rounded. This one records an approval, with a shortened answer:

```bash
curl -X POST http://localhost:8000/recommendations/799/approve \
  -H "X-API-Key: $PRICEPILOT_API_KEY" -H "Content-Type: application/json" \
  -d '{"actor": "pricing.manager", "note": "Agreed in weekly review"}'
```

```json
{"recommendation_id": 799, "status": "approved", "actor": "pricing.manager", "approved_price": 272.99}
```

Errors always have the same shape: `{"error": {"code", "message", "request_id", "details"}}`.

| Area | Endpoints |
| --- | --- |
| Data | `GET /health`, `/products`, `/products/{product_id}` |
| Analytics | `GET /analytics/overview`, `/analytics/competitors`, `/analytics/elasticity`, `/forecasts` |
| Pricing | `GET /recommendations`, `POST /recommendations/generate`, `/recommendations/{id}/approve`, `/recommendations/{id}/reject`, `/recommendations/decisions`, `GET /recommendations/approved`, `POST /scenarios/simulate` |
| Assistant | `POST /assistant/query`, `GET /reports/weekly` |
| Automation | `/workflows/*`, used by n8n |

## Automation

Four [n8n](https://n8n.io) workflows cover the daily refresh, competitor alerts, the weekly report and approvals, plus a shared error handler. Slack and email are switched off until you enable them. [Setup](docs/automation.md)

## Technology

Python 3.12, PostgreSQL 16, SQLAlchemy, Alembic, pandas, NumPy, SciPy, scikit-learn, XGBoost, FastAPI, Pydantic, Streamlit, Plotly, Anthropic SDK, n8n, Docker, pytest, Ruff, GitHub Actions. statsmodels serves as an independent check on the Poisson estimator in the tests.

## Tests

620 automated tests cover 96% of the core and API code. They include property tests for the optimizer, a comparison of the Poisson estimator with statsmodels, SQL reports recalculated in pandas, and integration tests against a real PostgreSQL server. CI requires at least 85% coverage.

```powershell
.\scripts\tasks.ps1 test
```

## Documentation

| Topic | File |
| --- | --- |
| Why it exists, and is it ready? | [Business case](docs/business_case.md), [pilot plan](docs/pilot_plan.md) |
| Structure and database | [Architecture](docs/architecture.md), [data dictionary](docs/data_dictionary.md) |
| Methods | [Econometrics](docs/econometric_methodology.md), [forecasting](docs/forecasting.md), [optimization](docs/pricing_optimization.md), [notebook](notebooks/price_elasticity.ipynb) |
| Evidence | [Evaluation](docs/model_evaluation.md), [test protocol](evaluation/PROTOCOL.md) |
| Using it | [Your own data](docs/data_onboarding.md), [deployment](docs/deployment.md), [operations and model governance](docs/operations.md), [automation](docs/automation.md) |

## Limitations

- The gain in the simulator did not carry over to unfamiliar markets. Treat projections as ideas to test.
- Products are priced one by one, without substitutes or bundles.

[All limitations](docs/limitations.md)

## Development

I defined the business problem, analytical requirements and evaluation criteria for PricePilot. I used AI-assisted development tools extensively throughout implementation. The project includes reproducible experiments, independent holdout tests and documented corrections to support transparent evaluation.

## License

[MIT](LICENSE)

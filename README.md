# PricePilot

**Pricing decision support for a fictional US auto and motorcycle parts distributor.** PricePilot estimates how customers react to price, forecasts demand, and recommends price changes that raise contribution profit within limits set by management. A person approves every change.

> All data is synthetic. Every profit figure is a simulation result, not a real business outcome.

![Pricing Intelligence page](assets/screenshots/pricing_intelligence.png)

## Results at a glance

| Question | Measured answer |
| --- | --- |
| Does the elasticity method recover the truth? | Naive regression: -0.24. PricePilot: **-2.60**. True average in the simulator: -2.71 |
| How good is the forecast? | **20.7%** error (WAPE) on four-week product demand, against 39.9% for last year's sales and 15.3% for a perfect model |
| Does pricing improve? | Simulated contribution **+2.2%** against existing prices (95% interval 2.1% to 2.3%), with units +4.0% |
| When does it lose? | A 15% cost jump: plain cost-plus earns more. Elasticities overstated by 30%: the gain falls to +0.1% |

### Strategy comparison

24 simulated weeks, 1,000 products, 20 random seeds. Every strategy meets the same customers, costs and competitor prices.

| Strategy | Contribution | Units | Revenue |
| --- | ---: | ---: | ---: |
| Existing prices | baseline | baseline | baseline |
| Cost-plus | +0.4% | +3.5% | +3.5% |
| Competitor matching | -6.8% | +19.4% | +12.0% |
| Fixed margin | +0.0% | +2.3% | +0.0% |
| Rule-based | -1.4% | +6.6% | +4.6% |
| **PricePilot** | **+2.2%** | **+4.0%** | **-1.2%** |
| *Same engine with perfect information* | *+4.0%* | *+4.3%* | *-0.2%* |

In five more markets with different products, costs and elasticities, PricePilot gained between 2.0% and 3.8% and beat every simple rule each time. See [model evaluation](docs/model_evaluation.md) for every scenario, including the ones PricePilot loses.

## Quick start

You need [uv](https://docs.astral.sh/uv/). No Docker, database, API key or account is required.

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

`demo` builds a 120-product market in about two minutes. `full` builds the 1,000-product market behind the results above in about six minutes. Both use a private PostgreSQL server that the project starts for you.

To look at the full results without building anything, run `setup`, then:

```powershell
$env:PRICEPILOT_STORE = "snapshot"; uv run --no-sync streamlit run dashboard/app.py
```

With Docker, use `docker compose up --build`. See [deployment](docs/deployment.md) for Windows tips, Docker and a public read-only demo.

## How it works

```mermaid
flowchart LR
    A[Synthetic market<br/>672,811 order lines] --> B[(PostgreSQL)]
    B --> C[Elasticity<br/>how demand reacts]
    B --> D[Forecast<br/>how much demand]
    C --> E[Optimizer<br/>limits and evidence tests]
    D --> E
    E --> F[Person approves<br/>or rejects]
    E --> G[Dashboard, API,<br/>assistant, PDF, n8n]
    A -.->|hidden truth| H[Evaluation only]
    C -.-> H
    E -.-> H
```

1. **Elasticity.** Poisson regression with fixed effects, supplier cost as an instrument, and shrinkage for products with little price history. [Method](docs/econometric_methodology.md)
2. **Forecast.** Five models compared on time-ordered splits. A regularized Poisson regression tied with XGBoost and is simpler, so it was chosen. [Evaluation](docs/model_evaluation.md)
3. **Optimizer.** Tests about 40 prices per product under 200 versions of demand, within limits on price change, margin, competitor gap and total volume. Weak evidence leaves the price alone or sends it to a person. [Method](docs/pricing_optimization.md)
4. **Assistant.** Answers questions in plain English using approved read-only functions, and every figure is checked against their results. It works offline by default and can use Claude when you add a key.

Models and optimizer code cannot import the simulator's hidden parameters. A test enforces it.

## Business SQL

Eighteen queries in [`sql/queries`](sql/queries) answer questions such as "did revenue change because of price, volume or mix?" Run one from the terminal, or leave out the name to list them:

```powershell
uv run --no-sync pricepilot query price_volume_mix
```

## Screenshots

| | |
| --- | --- |
| ![Executive Overview](assets/screenshots/executive_overview.png) | ![Demand and Elasticity](assets/screenshots/demand_elasticity.png) |
| ![Competitor Intelligence](assets/screenshots/competitor_intelligence.png) | ![Scenario Simulator](assets/screenshots/scenario_simulator.png) |
| ![AI Pricing Assistant](assets/screenshots/ai_assistant.png) | ![Model Performance and Governance](assets/screenshots/governance.png) |

There is also a two-page [executive report](docs/executive_report.pdf).

## API

Reading needs no key. Endpoints that write need `X-API-Key`, and stay off until you set `PRICEPILOT_API_KEY`.

```bash
curl "http://localhost:8000/recommendations?action=increase&limit=1"
```

```json
{
  "total": 29, "limit": 1, "offset": 0,
  "items": [{
    "sku": "BRK-0012", "action": "increase", "status": "pending",
    "current_price": 222.99, "recommended_price": 244.99,
    "elasticity": -2.02, "profit_impact": 1234.03,
    "profit_impact_low": 476.61, "profit_impact_high": 2145.42,
    "confidence": "high", "risk": "medium",
    "binding_constraints": ["maximum increase"]
  }]
}
```

The example is shortened and rounded. This one records an approval:

```bash
curl -X POST http://localhost:8000/recommendations/12/approve \
  -H "X-API-Key: $PRICEPILOT_API_KEY" -H "Content-Type: application/json" \
  -d '{"actor": "pricing.manager", "note": "Agreed in weekly review"}'
```

```json
{"recommendation_id": 12, "status": "approved", "actor": "pricing.manager", "note": "Agreed in weekly review"}
```

Errors always have the same shape: `{"error": {"code", "message", "request_id", "details"}}`.

| Area | Endpoints |
| --- | --- |
| Data | `GET /health`, `/products`, `/products/{product_id}` |
| Analytics | `GET /analytics/overview`, `/analytics/competitors`, `/analytics/elasticity`, `/forecasts` |
| Pricing | `GET /recommendations`, `POST /recommendations/generate`, `/recommendations/{id}/approve`, `/recommendations/{id}/reject`, `/scenarios/simulate` |
| Assistant | `POST /assistant/query`, `GET /reports/weekly` |
| Automation | `/workflows/*`, used by n8n |

## Automation

Four [n8n](https://n8n.io) workflows cover the daily refresh, competitor alerts, the weekly report and approvals, plus a shared error handler. Slack and email are switched off until you enable them. [Setup](docs/automation.md)

## Technology

Python 3.12, PostgreSQL 16, SQLAlchemy, Alembic, pandas, NumPy, SciPy, scikit-learn, XGBoost, FastAPI, Pydantic, Streamlit, Plotly, Anthropic SDK, n8n, Docker, pytest, Ruff, GitHub Actions. statsmodels serves as an independent check on the Poisson estimator in the tests.

## Tests

365 automated tests cover 97% of the core and API code. They include property tests for the optimizer, a comparison of the Poisson estimator with statsmodels, and integration tests against a real PostgreSQL server. CI is configured to require at least 85% coverage.

```powershell
.\scripts\tasks.ps1 test
```

## Documentation

| Topic | File |
| --- | --- |
| Why it exists | [Business case](docs/business_case.md) |
| Structure and database | [Architecture](docs/architecture.md), [data dictionary](docs/data_dictionary.md) |
| Methods | [Econometrics](docs/econometric_methodology.md), [optimization](docs/pricing_optimization.md), [evaluation](docs/model_evaluation.md), [notebook](notebooks/price_elasticity.ipynb) |
| Running it | [Deployment](docs/deployment.md), [automation](docs/automation.md) |
| Honest limits | [Limitations](docs/limitations.md) |

## Limitations

The simulator and the pricing model share some assumptions, so the simulated gain is likely to be optimistic. Products are priced independently, with no cannibalization. The live Claude integration was tested with a simulated client only, and Docker and CI have not run yet. The [full list](docs/limitations.md) is worth reading before quoting a number.

Next steps would be a randomized price test, substitution between similar products, and customer loss over a longer horizon.

## License

[MIT](LICENSE)

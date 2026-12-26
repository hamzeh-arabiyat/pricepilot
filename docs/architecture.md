# Architecture

## Overview

```mermaid
flowchart LR
    SIM[Market simulator] -->|parquet files| ING[Validation and<br/>idempotent ingestion]
    OWN[Company files<br/>CSV, Excel, PostgreSQL] -->|checked import| ING
    SIM -.->|hidden truth| EVAL[Evaluation only]
    ING --> DB[(PostgreSQL)]
    DB --> SQL[21 business SQL queries]
    DB --> ECO[Elasticity model]
    DB --> FC[Demand forecast]
    ECO -->|slope| OPT[Price optimizer]
    FC -->|level| OPT
    OPT -->|pending recommendations| DB
    ECO --> EVAL
    OPT --> EVAL
    SQL --> SVC[Service layer]
    DB --> SVC
    SVC --> API[FastAPI]
    SVC --> UI[Streamlit dashboard]
    SVC --> AI[Assistant: Claude or offline]
    SVC --> PDF[Executive PDF<br/>and Excel workbook]
    N8N[n8n workflows] -->|HTTP| API
    AI --> UI
    AI --> API
```

The dashboard and the API call the same service functions, so they cannot disagree about a number.

## Folders

| Path | Responsibility |
| --- | --- |
| `src/pricepilot/simulation` | Generates the market, holds the hidden truth, runs the strategy backtest |
| `src/pricepilot/data` | Validates simulator files and loads them idempotently |
| `src/pricepilot/onboarding` | Reads, checks, scores and imports company data, with history and undo |
| `src/pricepilot/database` | Tables, connection handling, SQL loader |
| `src/pricepilot/analytics` | KPI formulas and product segmentation |
| `src/pricepilot/econometrics` | Estimation panel, fixed-effects estimators, elasticities |
| `src/pricepilot/forecasting` | Features, candidate models, time-ordered validation |
| `src/pricepilot/optimization` | Policy, candidate prices, portfolio limits, explanations |
| `src/pricepilot/services` | Use cases that combine the modules above |
| `src/pricepilot/ai` | Assistant, approved functions, grounding check, cost control |
| `src/pricepilot/reporting` | Two-page PDF and Excel workbook |
| `api`, `dashboard` | Thin interfaces over the services |
| `sql/queries`, `sql/datasets`, `sql/views` | Business questions, inputs of the services, shared views |
| `evaluation` | Test markets, their runner and the test on real sales |
| `workflows/n8n` | Importable automations |

## Database

```mermaid
erDiagram
    categories ||--o{ products : groups
    suppliers ||--o{ products : supplies
    products ||--o{ product_prices : "weekly price and cost"
    products ||--o{ competitor_prices : "is compared with"
    competitors ||--o{ competitor_prices : quotes
    products ||--o{ inventory_snapshots : "is stocked"
    regions ||--o{ inventory_snapshots : holds
    regions ||--o{ customers : "is home to"
    customers ||--o{ transactions : places
    transactions ||--|{ transaction_items : contains
    products ||--o{ transaction_items : "is sold in"
    promotions ||--o{ promotion_products : covers
    products ||--o{ promotion_products : "is promoted in"
    model_runs ||--o{ elasticity_estimates : produces
    model_runs ||--o{ demand_forecasts : produces
    model_runs ||--o{ strategy_results : produces
    products ||--o{ elasticity_estimates : has
    products ||--o{ demand_forecasts : has
    products ||--o{ pricing_recommendations : receives
    pricing_recommendations ||--o{ recommendation_history : "is audited by"
    products ||--o{ competitor_alerts : triggers
    competitors ||--o{ competitor_alerts : causes

    products {
        int product_id PK
        string sku UK
        int category_id FK
        int supplier_id FK
        numeric variable_cost
    }
    transaction_items {
        bigint line_id PK
        bigint transaction_id FK
        int product_id FK
        int quantity
        numeric unit_price
        numeric unit_cost
    }
    pricing_recommendations {
        int recommendation_id PK
        string batch_key
        int product_id FK
        numeric current_price
        numeric recommended_price
        float profit_impact
        string action
        string status
    }
    recommendation_history {
        int history_id PK
        int recommendation_id FK
        string from_status
        string to_status
        string actor
    }
```

`workflow_runs`, `data_quality_issues`, `ai_usage`, `business_settings` and `data_imports` stand alone and are left out of the diagram. Every column is described in the [data dictionary](data_dictionary.md).

## Decisions and trade-offs

**Hidden truth is separated by an import rule, not by good intentions.** The simulator writes its parameters to `data/ground_truth`. Only `pricepilot.simulation` may read that folder, and a test parses every module's imports to enforce it.

**The forecast gives the level, the elasticity gives the slope.** A forecasting model learns correlations. Asking it "what if the price were 8% higher?" would return the effect of every past price move, including those managers made because demand was already strong. The optimizer takes expected demand at today's price from the forecast and the price response from the econometric model.

**Real PostgreSQL without Docker.** The project uses PostgreSQL features such as `ON CONFLICT`, `COPY`, window functions, triggers and materialized views, so SQLite would not do. The optional `embedded` dependency starts a private PostgreSQL 16 server from a Python package. Compose uses the official image. The code sees only a connection URL.

**Two data stores behind one interface.** `PostgresStore` reads the database. `SnapshotStore` reads 2.4 MB of committed files and refuses every write. That lets a public demo run with no database, no key and no write path.

**Idempotent loading.** Files are copied into a staging table, deduplicated and merged with `INSERT ... ON CONFLICT`. Loading the same file twice changes nothing. Rows that fail validation go to `data_quality_issues` instead of being silently dropped.

**Idempotent recommendations.** Each batch has a key derived from its date, policy, inputs and engine version. The same request returns the stored batch.

**One consistent view of the data.** Recommendations read all inputs in one repeatable-read transaction. If an import finishes meanwhile, the result is discarded with a clear message.

**The audit trail is enforced by the database.** A trigger rejects updates, deletes and truncation of `recommendation_history`, so an application bug cannot rewrite history.

**n8n only orchestrates.** Workflows call the API and hold no business logic. Pricing rules live in tested Python.

## Security

- Secrets come from environment variables and are held as `SecretStr`.
- Endpoints that write need an API key, compared in constant time. With no key configured, writes are off.
- SQL uses bound parameters. The assistant cannot send SQL at all.
- Containers run as a non-root user, and Compose publishes ports on localhost only.
- Product and competitor text is cleaned and marked as untrusted before a language model sees it.

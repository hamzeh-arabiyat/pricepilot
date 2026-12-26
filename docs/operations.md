# Operations and model governance

For a company that runs PricePilot on its own data. The [pilot plan](pilot_plan.md) says when that makes sense.

## Private deployment

One small server is enough: 2 CPU cores, 4 GB of memory, PostgreSQL 16.

1. Create an empty database and two roles: an owner that runs migrations and imports, and a restricted role for the API and dashboard.
2. Set `PRICEPILOT_DATABASE_URL`, `PRICEPILOT_API_KEY` (long and random) and `PRICEPILOT_DATA_DIR` in the environment, never in a file under version control.
3. Put the dashboard and API behind the company's reverse proxy with HTTPS and single sign-on. PricePilot has **no user accounts**: anyone who can open the dashboard can read all prices and costs. The key identifies the application, and the name typed at approval is not verified.
4. Leave Claude switched off unless the company accepts that product names, prices and margins of the question are sent to Anthropic.

## Routine

| When | What | How |
| --- | --- | --- |
| Weekly | Import new data | [Data onboarding](data_onboarding.md) |
| Weekly | Read the forecast check | `health` in the answer of `POST /workflows/forecast-refresh`, or the n8n run |
| Every four weeks | New recommendations, review, export | `pricepilot optimize`, Pricing Intelligence page |
| Quarterly, or when `health.retrain` is true | Retrain | `pricepilot train` |

## Backup and recovery

Two things hold state: the database, and the data folder with every accepted import and the trained model.

```bash
pg_dump --format=custom --file=pricepilot.dump "$PRICEPILOT_DATABASE_URL"
tar -czf pricepilot-data.tar.gz "$PRICEPILOT_DATA_DIR"
```

Restore into an empty database, then check that `/health` answers and that the number of recommendations matches:

```bash
pg_restore --no-owner --dbname="$PRICEPILOT_DATABASE_URL" pricepilot.dump
```

| Problem | What to do |
| --- | --- |
| A wrong file was imported | `pricepilot imports --restore ID` |
| A wrong price was approved | Load the old price from the export into your price system. The approval stays in the audit trail; record a new decision in the next round |
| Calculation reports that the data changed | An import ran at the same time. Run it again. Nothing was stored |
| The model file is missing | `pricepilot train` |
| Everything is lost | Restore both backups. Models can be rebuilt from the data, approvals cannot |

## Updating

1. Back up.
2. `git pull`, then `uv sync --frozen`.
3. `uv run --no-sync alembic upgrade head` updates the tables. An import does this too. To step back, restore the backup.
4. Generate recommendations again. The engine version is part of each batch, so old and new advice never mix.

## Monitoring

- `GET /health` for uptime checks.
- Logs are JSON lines with a request id. Watch for `forecast needs retraining` and for level `ERROR`.
- `workflow_runs` holds every automation run. The error handler records failures there. An outside check should also notice when *no* run appears for a day, because a stopped scheduler reports nothing.
- `ai_usage` holds the cost of every Claude call.

## Model governance

**Inventory**

| Model | Used for | Owner's check |
| --- | --- | --- |
| Demand forecast | Units at today's price | Error, bias and range coverage on unseen weeks |
| Elasticity | Effect of a price change | Interval, reliability label, comparison with the previous run |
| Optimizer | Proposal within limits | Share approved, realized against projected gain |

**Rules**

1. Every run is stored in `model_runs` with its data date, settings and scores.
2. A model is used only after its scores on unseen weeks were read by a person.
3. Limits live in `PricingPolicy`. Changing one creates a new batch with the policy inside its key.
4. No price changes without a named approval. The database refuses edits and deletions in the approval history.
5. When a test influences a decision about the model, it is development from then on. A new claim needs a new unseen test.
6. Results that disappoint are published like the others.

**Known failure modes**

| Failure | Sign | Protection |
| --- | --- | --- |
| Elasticity biased because an important rival is missing | Implausible values, wide intervals | Reliability label; list all rivals before the pilot |
| Costs jump | Many manual reviews, margin falls | Pass-through proposals; clear reviews first |
| Substitutes repriced in opposite directions | Units move between two brands of one part | None in the engine. The reviewer must look at the product family |
| Customers leave for good | Units keep falling after the price settles | Volume floor; the comparison group in the pilot |
| Box price entered as unit price | Extreme margin | Import rejects values ten times off, and notes three times |
| Demand changes level | `health.retrain`, bias above 10% | Retrain; until then treat forecasts as unreliable |

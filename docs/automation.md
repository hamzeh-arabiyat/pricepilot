# Automation with n8n

Five workflow files are in `workflows/n8n`. They call the PricePilot API and contain no pricing logic.

| File | Trigger | What it does |
| --- | --- | --- |
| `daily_pricing_analysis.json` | Daily, 06:00 | Loads competitor prices, checks data quality and stops if it fails, refreshes forecasts, generates recommendations, logs the run |
| `competitor_price_alert.json` | Every 4 hours | Finds significant competitor moves, estimates the weekly revenue effect, logs the run |
| `weekly_executive_report.json` | Monday, 07:00 | Fetches the weekly report and formats it for Slack and email. Not retried automatically, because with Claude switched on each call costs money |
| `pricing_approval.json` | Webhook | Checks and records an approval or rejection with actor and note |
| `error_handler.json` | When another workflow fails | Records the failure in the audit log |

**Slack and email nodes are disabled in every workflow.** Nothing leaves your machine until you enable them and add your own credentials.

## Setup

1. Set `PRICEPILOT_API_KEY` in `.env`. Without it, the API refuses writes and the workflows fail.
2. Start n8n. With Docker:

   ```bash
   docker compose --profile automation up --build
   ```

   Then open http://localhost:5678 and create the local owner account.
3. Create a credential of type **Header Auth** named `PricePilot API key`. Header name: `X-API-Key`. Value: your key.
4. Import the five files with **Workflows > Import from file**. Import `error_handler.json` first.
5. In each workflow, open the HTTP nodes and choose the credential. In the workflow settings, choose *PricePilot error handler* as the error workflow, because an import may not keep that link.
6. Open the **Settings** node. `api_url` is `http://api:8000` for Compose. Use `http://localhost:8000` if n8n runs directly on your machine.
7. Run each workflow once by hand, then activate it. The error handler does not need to be activated.

To enable delivery, enable the Slack or email node, choose your credential and set the channel or address.

## Approval webhook

```bash
curl -X POST http://localhost:5678/webhook/pricing-approval \
  -H "X-API-Key: $PRICEPILOT_API_KEY" -H "Content-Type: application/json" \
  -d '{"recommendation_id": 1, "decision": "approve", "actor": "pricing.manager", "note": "Agreed in review"}'
```

It answers 200 on success, 403 for a wrong key, 404 for an unknown item, 409 if the item was already decided and 422 for an invalid body. Approving records a decision. It does not change any price.

## Reliability

- **Idempotency.** Each run sends a key made of the workflow and execution id, and `workflow_runs` accepts each key once. Recommendation batches have their own key, so a repeated request returns the stored batch.
- **Retries.** HTTP nodes try three times, except the weekly report.
- **Approvals answer first.** The webhook replies with the decision before writing its log, so a logging problem never looks like a failed approval.
- **Drift.** The forecast refresh returns `health.retrain`. The workflow stores it with the run.
- **Failures.** The error workflow writes a `failed` row, visible on the governance page.

## What was tested

| Check | Result |
| --- | --- |
| Import of all five files into n8n 1.123.112 | Works |
| Schedule triggers, set to every minute for the test | 13 runs of the three scheduled workflows, all successful |
| Email, sent to a mail server on the same computer that keeps everything | 18 messages arrived, one or more from each workflow |
| Approval webhook with a wrong key, a valid, a repeated, an invalid and an unknown request | 403, 200, 409, 422, 404 |
| A deliberately broken copy, run five times | Recorded five times as failed, five warning emails |

Unit tests also check that the files hold no credentials, that delivery nodes stay disabled, and that every endpoint exists.

**Not tested:** delivery to a real mailbox or to Slack, weeks of continuous running, and n8n inside Docker Compose.

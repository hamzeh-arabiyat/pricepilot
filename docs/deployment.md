# Deployment

| Option | Needs | Writes allowed | Use it for |
| --- | --- | --- | --- |
| Local | uv | Yes, with a key | Development, learning |
| Docker Compose | Docker | Yes, with a key | A complete local stack with n8n |
| Hosted read-only demo | A free Streamlit account | No | A public link for your resume |

## Local on Windows

Install uv, then open a new terminal:

```powershell
winget install astral-sh.uv
```

Keep the project in a short folder such as `C:\dev\pricepilot`. Windows cannot load some libraries from a very long path, and `setup` stops with a message if yours is too long.

From the project folder:

```powershell
.\scripts\tasks.ps1 setup
.\scripts\tasks.ps1 demo
.\scripts\tasks.ps1 run
```

If PowerShell blocks scripts, allow them for the current window only with `Set-ExecutionPolicy -Scope Process Bypass`.

On macOS or Linux use `make setup`, `make demo` and `make run`. The dashboard opens on http://localhost:8501 and the API documentation on http://localhost:8000/docs.

## Docker Compose

```bash
cp .env.example .env
docker compose up --build
```

This starts PostgreSQL, builds the demo data once, then starts the API and the dashboard. Add `--profile automation` for n8n. Ports are published on localhost only.

> Compose was validated against its schema but not run on the development machine, which has no Docker. The CI workflow builds and starts the stack, so its first run on GitHub is the real test.

## Public read-only demo

The repository contains a 2.3 MB extract of the full-size results. In snapshot mode the dashboard needs no database and refuses all writes.

**Streamlit Community Cloud**

1. Push the repository to GitHub.
2. On https://share.streamlit.io choose **Create app** and select the repository.
3. Set the main file to `dashboard/app.py` and Python to 3.12 under *Advanced settings*.
4. Add one secret: `PRICEPILOT_STORE = "snapshot"`.
5. Deploy. Do not add an Anthropic key to a public demo.

**Any container host**

The image starts the snapshot dashboard on port 8501 by default:

```bash
docker build -t pricepilot .
docker run -p 8501:8501 pricepilot
```

These hosted steps have not been carried out. Nothing was published while building the project.

## Settings

All settings are environment variables. `.env.example` lists the common ones.

| Variable | Default | Meaning |
| --- | --- | --- |
| `PRICEPILOT_SCALE` | `demo` | `demo` (120 products) or `full` (1,000 products) |
| `PRICEPILOT_DATABASE_URL` | empty | Empty starts the embedded PostgreSQL |
| `PRICEPILOT_STORE` | `postgres` | `snapshot` for the read-only demo |
| `PRICEPILOT_API_KEY` | empty | Needed for every write |
| `PRICEPILOT_AI_ENABLED` | `false` | Must be `true` as well as setting `ANTHROPIC_API_KEY` |
| `PRICEPILOT_AI_MODEL` | `claude-opus-5-6` | Any Claude model id |
| `PRICEPILOT_AI_DAILY_BUDGET_USD` | `1.00` | Live calls stop for the day at this estimated spend |

## Turning on live Claude answers

1. Create an API key in the Anthropic Console.
2. In `.env`, set `ANTHROPIC_API_KEY` and `PRICEPILOT_AI_ENABLED=true`.
3. Restart the app. The assistant page then shows live mode, and answers show their token use and cost.

Calls cost money. The default model costs $4 per million input tokens and $20 per million output tokens, and requires 30-day data retention on the Anthropic account.

## Before running this for a real company

- Put the dashboard and API behind single sign-on. The shared key identifies the application, not the person.
- Use a managed PostgreSQL with backups, and give the application a role that cannot change tables.
- Replace the simulator with real extracts in the same file format, and rerun every validation.
- The answer cache and the request limit are per process. Move them to a shared store before running several copies.

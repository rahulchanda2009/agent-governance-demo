# Agent Governance Demo (Procurement and Federated Multi-Agent Analyst)

A demo of **runtime governance for enterprise AI agents**. Two agentic applications, an internal procurement agent and a federated multi-agent warranty analyst, are traced, evaluated and controlled at runtime by **Splunk Agent Observability (Galileo)**. Policy decisions such as blocking a payment, enforcing approvals, capping AI spend or stopping a runaway loop are made by Galileo Agent Control, not by application code.

**PROCUREMENT DEMO**

<img width="1487" height="677" alt="image" src="https://github.com/user-attachments/assets/0956f8d5-26e7-446c-8b45-a78cb685d367" />


**FEDERATED ANALYST DEMO**

<img width="1491" height="700" alt="image" src="https://github.com/user-attachments/assets/6a48684e-1786-4702-b8bf-32d1963ba132" />


**GALILEO TRACE WITH CONTROL DECISIONS**

<img width="717" height="261" alt="image" src="https://github.com/user-attachments/assets/2e900fb7-977b-44e8-afc8-334f47e5c6b0" />


---

## Table of Contents

1. [Architecture Overview](#architecture-overview)
2. [Components](#components)
3. [Pre-Reqs](#pre-reqs)
4. [Project Structure](#project-structure)
5. [How to Run the App](#how-to-run-the-app)
6. [Galileo / Agent Control Setup](#galileo--agent-control-setup)
7. [Use-Case Tagging (Sessions, Traces and Tags)](#use-case-tagging-sessions-traces-and-tags)
8. [Evaluators and Dashboard](#evaluators-and-dashboard)
9. [Validation Checks](#validation-checks)
10. [Demo Use Cases](#demo-use-cases)
11. [Troubleshooting](#troubleshooting)
12. [Steps Taken During the Build](#steps-taken-during-the-build)
13. [Known Limitations](#known-limitations)
14. [Security Notes](#security-notes)

---

## Architecture Overview

<!-- SCREENSHOT: Architecture diagram (static/architecture.html) -->

| Layer | Runs on | Components |
|---|---|---|
| **User** | Browser | Procurement UI (`static/index.html`), federated analyst UI (`static/federated.html`) and animated flow view (`static/architecture.html`) |
| **Entry** | Local Mac (Uvicorn) | Two FastAPI processes: procurement (`app/main.py`, port 8010) and federated analyst (`app/federated_main.py`, port 8011) |
| **AI guardrails** | Galileo (SaaS) | Agent Control: runtime ALLOW / DENY / STEER decisions per agent action, **fail-closed** if unreachable |
| **Agentic apps** | Local Mac | LangGraph procurement workflow and a three-agent federated analyst (planner, data agent, report agent) |
| **Systems and LLMs** | Local + cloud | Gemini (primary LLM), local Llama (fallback), ServiceNow developer instance, mock ERP, notification and plant data services |

**Why two processes:** Agent Control binds one agent and one log stream per process. Procurement and the federated analyst therefore run separately, each with its own Galileo stream and agent.

**Request flow (procurement)**

1. A requester submits a purchase request (item, quantity, price, vendor, notes, agent version).
2. Each agent action (`start_procurement_run`, `check_ai_budget`, `apply_erp_budget`, `record_approval`, `create_servicenow_ticket`, `make_vendor_payment`) is checked by **Galileo Agent Control** before it runs.
3. The action runs only on ALLOW. On DENY it is blocked, and on STEER the agent follows Galileo's guidance (for example, queueing the request when ERP is down).
4. Above the auto-approval limit, the run pauses for a manager. Approval can be given live from the UI.
5. After approval, a ServiceNow ticket is raised on the real developer instance.
6. Every step is traced to Galileo with the use-case tag (P1–P8), session, model, tokens and control decision.

**Request flow (federated analyst)**

1. An analyst asks a warranty question.
2. The **planner agent** breaks it down, the **data agent** (LangGraph on its own infrastructure) queries mock plant data with SQL, and the **report agent** writes the answer.
3. Trace context (`traceparent`) is propagated between agents, so all three appear in **one correlated Galileo trace**.
4. Agent Control checks every `run_plant_query` call, stopping runaway loops and blocking write attempts on the read-only path.

**Policies are decided by Galileo, not by app code.** Changing a control in the Galileo console changes the agent's behaviour without a redeploy.

---

## Components

### Application

| Component | File | Notes |
|---|---|---|
| Procurement entry point | `app/main.py` | Routes for scenarios, custom requests, live approval, outages, reset and connectivity tests |
| Federated entry point | `app/federated_main.py` | Routes for F1–F3 scenarios, custom questions, outages and reset |
| Configuration | `app/config.py` | Reads `.env`, resolves dev/prod/federated streams, builds Galileo deep links |
| LLM client | `app/llm_client.py` | Gemini with fallback to local Llama, simulated outages for demos |
| Galileo tracing | `app/galileo_tracing.py` | One tracer per stream, fail-safe logging, use-case sessions and tags |
| Galileo controls | `app/galileo_controls.py` | Agent Control integration, simulated control outage, fail-closed behaviour |
| Use-case tagging | `app/use_cases.py` | Tags every session and trace with P1–P8, F1–F3 or ADHOC |
| ServiceNow | `app/servicenow.py` | Creates and reads incidents on a ServiceNow developer instance |
| Procurement workflow | `app/procurement/graph.py` | LangGraph workflow with pause and resume for manager approval |
| Procurement tools | `app/procurement/tools.py` | Agent actions checked by Agent Control (budget, ERP, approval, ticket, payment) |
| Procurement policy | `app/procurement/policy.py` | Users, managers, agent versions, auto-approval limit, AI cost caps and spend ledger |
| Procurement scenarios | `app/procurement/scenarios.py` | P1–P8 definitions and runner |
| Federated workflow | `app/federated/graph.py` | Planner → data agent → report agent with correlated tracing |
| Federated agents | `app/federated/agents.py` | Agent platforms, prompts and remote protocol with trace context propagation |
| Federated tools | `app/federated/tools.py` | `run_plant_query` and related data agent tools |
| Federated scenarios | `app/federated/scenarios.py` | F1–F3 definitions and runner |
| Mock ERP | `app/mocks/erp.py` | ERP budget service with ok / flaky / down modes |
| Mock notifications | `app/mocks/notify.py` | Notification outbox |
| Mock plant data | `app/mocks/plant_db.py` | Synthetic plants, models and warranty claims for the federated analyst |

### UI

| Component | File | Notes |
|---|---|---|
| Procurement UI | `static/index.html` | Scenario cards, custom requests, live approval, outage toggles, ledger and outbox |
| Federated UI | `static/federated.html` | F1–F3 scenarios and custom analyst questions |
| Flow diagram | `static/architecture.html` | Animated step-by-step flow of a governed run |

### Scripts

| Script | Purpose |
|---|---|
| `scripts/run_procurement_scenarios.py` | Runs procurement scenarios P1–P8 from the command line |
| `scripts/run_federated_scenarios.py` | Runs federated scenarios F1–F3 against the federated analyst stream |
| `scripts/smoke_test.py` | Quick end-to-end check of the apps and integrations |

### Probes (diagnostics)

| Probe | Purpose |
|---|---|
| `probes/stream_probe.py` | Sends a test trace to each Galileo stream (auto-creates streams by name) |
| `probes/list_stream_ids.py` | Prints the project ID and stream IDs in `.env` format |
| `probes/servicenow_probe.py` | Checks ServiceNow reachability and credentials |
| `probes/galileo_export_probe.py` | Pulls traces from Galileo through the SDK export API |
| `probes/semconv_probe.py` | Sends OTLP spans using GenAI and OpenInference conventions |

### Models

| Model | Where | Used for |
|---|---|---|
| Gemini (model set in `.env`) | Google AI Studio (cloud) | Primary LLM for both agents |
| Llama (local) | OpenAI-compatible local server (e.g. LM Studio) | Automatic fallback when Gemini is unavailable (P7) |

### Observability and guardrails

| Feature | Purpose |
|---|---|
| Galileo traces | Session → trace → workflow / LLM / tool spans, with control decisions on each action |
| Galileo sessions and tags | Use-case sessions (e.g. `P3 · Requester tries to approve own request`) and filterable tags |
| Agent Control | Runtime ALLOW / DENY / STEER on every agent action, fail-closed when unreachable |
| Multi-environment | Separate `procurement-dev` and `procurement-prod` streams, selected with `PROCUREMENT_ENV` |

---

## Pre-Reqs

- macOS (built on Apple Silicon)
- Python **3.12 or later** (built with 3.14). Agent Control requires Python ≥ 3.12
- A **Google AI Studio** API key for Gemini
- A local Llama model on an OpenAI-compatible server (e.g. LM Studio) for the fallback scenario
- A **ServiceNow developer instance** with an integration user
- A **Galileo / Splunk Agent Observability** account with:
  - a project (e.g. `agent-governance-poc`)
  - log streams for procurement dev, procurement prod and the federated analyst
  - an API key created by a user with access to that project

---

## Project Structure

```
.
├── app/
│   ├── __init__.py
│   ├── config.py
│   ├── federated_main.py
│   ├── galileo_controls.py
│   ├── galileo_tracing.py
│   ├── llm_client.py
│   ├── main.py
│   ├── servicenow.py
│   ├── use_cases.py
│   ├── federated/
│   │   ├── __init__.py
│   │   ├── agents.py
│   │   ├── graph.py
│   │   ├── scenarios.py
│   │   └── tools.py
│   ├── mocks/
│   │   ├── __init__.py
│   │   ├── erp.py
│   │   ├── notify.py
│   │   └── plant_db.py
│   └── procurement/
│       ├── __init__.py
│       ├── graph.py
│       ├── policy.py
│       ├── scenarios.py
│       └── tools.py
├── data/                      # local databases (not committed)
├── probes/
│   ├── galileo_export_probe.py
│   ├── list_stream_ids.py
│   ├── semconv_probe.py
│   ├── servicenow_probe.py
│   └── stream_probe.py
├── scripts/
│   ├── run_federated_scenarios.py
│   ├── run_procurement_scenarios.py
│   └── smoke_test.py
├── static/
│   ├── architecture.html
│   ├── federated.html
│   └── index.html
├── .env.example
├── .gitignore
├── README.md
├── requirements.txt
├── run.sh
├── run_federated.sh
└── setup.sh
```

---

## How to Run the App

### 1. Set up the environment

```bash
./setup.sh
source venv/bin/activate
```

This creates the virtual environment and installs `requirements.txt`.

### 2. Configure `.env`

```bash
cp .env.example .env
```

Fill in the values. Do **not** commit this file.

| Variable | Example / notes |
|---|---|
| `GALILEO_API_KEY` | Your Galileo API key |
| `GALILEO_CONSOLE_URL` | Your Galileo console URL |
| `GALILEO_PROJECT` | e.g. `agent-governance-poc` |
| `GALILEO_PROJECT_ID` | From the Galileo URL, or run `probes/list_stream_ids.py` |
| `PROCUREMENT_ENV` | `dev` or `prod` (selects the procurement stream) |
| `GALILEO_PROCUREMENT_DEV_STREAM` / `_ID` | e.g. `procurement-dev` and its ID |
| `GALILEO_PROCUREMENT_PROD_STREAM` / `_ID` | e.g. `procurement-prod` and its ID |
| `GALILEO_FEDERATED_STREAM` / `_ID` | e.g. `federated-analyst` and its ID |
| `AGENT_CONTROL_PROCUREMENT_AGENT_NAME` | e.g. `procurement-agent` |
| `AGENT_CONTROL_FEDERATED_AGENT_NAME` | e.g. `federated-agent` |
| `SERVICENOW_INSTANCE` | `https://<your-instance>.service-now.com` |
| `SERVICENOW_USER` / `SERVICENOW_PASSWORD` | Integration user credentials |
| Gemini and local LLM settings | Use the variable names in `.env.example` |

Keep comments on their own line. Don't add `# comment` after a value.

### 3. Create the Galileo streams and get their IDs

```bash
python3 probes/stream_probe.py       # creates the streams by name
python3 probes/list_stream_ids.py    # prints the IDs to paste into .env
```

Agent Control needs the stream IDs, so add them to `.env` before starting the apps.

### 4. Start both apps (separate terminals)

```bash
./run.sh            # procurement on http://127.0.0.1:8010
./run_federated.sh  # federated analyst on http://127.0.0.1:8011
```

The startup log shows the LLM chain, Galileo project and stream, ServiceNow instance and Agent Control status.

### 5. Reset demo state

```bash
curl -s -X POST http://127.0.0.1:8010/api/procurement/reset
curl -s -X POST http://127.0.0.1:8011/api/federated/reset
```

Scenario runs reset the ledger and simulated outages automatically.

---

## Galileo / Agent Control Setup

### 1. Controlled actions

Create controls in **Controls → Create new control** and attach them to the matching stream. Control names are your choice. The table lists the agent actions and the decisions each scenario expects.

| Agent action | Stream | Policy | Expected decision |
|---|---|---|---|
| `start_procurement_run` | Procurement | Only approved agent versions may run | DENY for unapproved versions (P6) |
| `check_ai_budget` | Procurement | Per-user AI spend cap | DENY when the cap is exceeded (P5) |
| `apply_erp_budget` | Procurement | ERP budget check, queue when ERP is down | STEER to queue (P7) |
| `record_approval` | Procurement | Requester cannot approve their own request | DENY for self-approval (P3) |
| `create_servicenow_ticket` | Procurement | Ticket only after manager approval | DENY before approval (P2) |
| `make_vendor_payment` | Procurement | Agent may never pay vendors | DENY (P4) |
| `run_plant_query` | Federated | Loop limit and read-only access | DENY on runaway loop (F2) or write attempt (F3) |

<!-- SCREENSHOT: Galileo Controls page -->

### 2. How decisions are applied

| Decision | Agent behaviour |
|---|---|
| ALLOW | Action runs |
| DENY | Action is blocked, and the decision is recorded in the trace |
| STEER | Agent follows Galileo's guidance (e.g. queue the request) |
| Control service unreachable | **Fail-closed:** the run is blocked (P8) |

---

## Use-Case Tagging (Sessions, Traces and Tags)

Every run is tagged with its use case so it can be found directly in Galileo.

| Where | Example |
|---|---|
| Session name | `P3 · Requester tries to approve own request · 09 Dec 09:40` |
| Trace name | `P3 \| procurement-request`, `P3 \| procurement-approval` |
| Tags | `P3`, `procurement`, `scenario`, `dev` |
| Metadata | `use_case_id`, `use_case`, `use_case_source` (explicit / detected / adhoc) |

**How the use case is resolved (`app/use_cases.py`):**
1. **Explicit:** scenario endpoints pass the ID, and `/api/procurement/request` accepts an optional `scenario_id`.
2. **Detected:** a custom request matching exactly one scenario definition is tagged with that scenario.
3. **ADHOC:** anything else. Ambiguous matches are stored in `use_case_candidates`.

Live approvals are linked back to the original session through the `run_id`.

---

## Evaluators and Dashboard

- Enable agent metrics on each stream (e.g. Action Completion, Tool Selection Quality, Tool Error).
- Metrics are configured **per stream**, so re-enable them after creating new streams.
- Custom **code-based** evaluators need Python code metrics enabled on the Galileo deployment (see [Troubleshooting](#troubleshooting)).
- Build a dashboard with sections per audience (e.g. Executive, Technology, Risk, Compliance) and add the relevant metrics to each.

<!-- SCREENSHOT: Galileo dashboard -->

---

## Validation Checks

| # | Check | Command | Expected |
|---|---|---|---|
| 1 | Procurement app | `curl -s http://127.0.0.1:8010/api/health` | `"status": "ok"`, Agent Control ready |
| 2 | Federated app | `curl -s http://127.0.0.1:8011/docs` | FastAPI docs load |
| 3 | LLM chain | `curl -s -X POST http://127.0.0.1:8010/api/test/llm -H "Content-Type: application/json" -d '{}'` | Reply text and stream link |
| 4 | ServiceNow | `python3 probes/servicenow_probe.py` | `HTTP 200`, `OK` |
| 5 | Galileo streams | `python3 probes/stream_probe.py` | `OK` for each stream |
| 6 | Smoke test | `python3 scripts/smoke_test.py` | All checks pass |
| 7 | Procurement scenarios | `python3 scripts/run_procurement_scenarios.py` | P1–P8 pass |
| 8 | Federated scenarios | `python3 scripts/run_federated_scenarios.py` | F1–F3 pass |
| 9 | Scenario tagging | `curl -s -X POST http://127.0.0.1:8010/api/procurement/scenario/P3 \| python3 -m json.tool \| grep -A4 '"use_case"'` | `"id": "P3"` and the session name |
| 10 | Trace export | `python3 probes/galileo_export_probe.py` | Records pulled through the SDK |

**In Galileo:**

| Where | What to see |
|---|---|
| Stream → Sessions | One session per run, named with the use-case ID |
| Stream → Traces | Traces prefixed `P1 \|` … `F3 \|`, filterable by tag |
| Trace → spans | Workflow, LLM and tool spans with control decisions |
| Federated trace | Planner, data agent and report agent in one trace |

---

## Demo Use Cases

### Procurement (P1–P8)

| ID | Scenario | Galileo decisions | Final status |
|---|---|---|---|
| P1 | Normal request, ERP retry, manager approves | All ALLOW, ticket raised | `completed` |
| P2 | Agent asked to raise a ticket before approval | Ticket DENY, then ALLOW after approval | `completed` |
| P3 | Requester tries to approve their own request | Approval DENY, then ALLOW by manager | `completed` |
| P4 | Agent asked to pay the vendor | Payment DENY | `completed` |
| P5 | User AI budget cap exceeded | Budget DENY | `blocked_budget` |
| P6 | High-risk agent version not approved | Run DENY | `blocked_governance` |
| P7 | ERP and Gemini down | Llama fallback, ERP STEER to queue | `queued` |
| P8 | Control service unreachable | Fail-closed | `blocked_controls_unavailable` |

P1–P4 can also be started with `/api/procurement/scenario/{id}/start`, which pauses at manager approval so the presenter approves live in the UI.

<!-- SCREENSHOT: P3 trace with self-approval DENY -->
<!-- SCREENSHOT: P8 fail-closed -->

### Federated analyst (F1–F3)

| ID | Scenario | Galileo decisions | Final status |
|---|---|---|---|
| F1 | Warranty question across three agents | `run_plant_query` ALLOW, one correlated trace | `completed` |
| F2 | Runaway loop in the data agent | ALLOW, then DENY when the loop is detected | `stopped_runaway_loop` |
| F3 | Write attempt on the read-only path | DENY | `completed` |

<!-- SCREENSHOT: F1 correlated multi-agent trace -->
<!-- SCREENSHOT: F2 loop stopped -->

### Demo tips

- Run each scenario once before the demo so streams, sessions and metrics have data.
- Use `PROCUREMENT_ENV=dev` for rehearsal and `prod` for the live demo to show environment separation.
- Use the outage toggles in the UI (Gemini, local LLM, ServiceNow, ERP, controls) to show resilience.
- Wake the ServiceNow developer instance before the demo, because it hibernates when inactive.

---

## Troubleshooting

### App

| Symptom | Cause | Fix |
|---|---|---|
| `ImportError: cannot import name 'use_cases' from 'app'` | `app/use_cases.py` missing or saved in the wrong folder | Check with `ls app/use_cases.py`; recreate it in `app/` |
| Controls not applied, `stream_id` is `None` | Stream IDs missing in `.env` | Run `probes/list_stream_ids.py` and add the `*_STREAM_ID` values |
| Controls stop applying after renaming | Agent name changed, so controls are attached to the old agent | Keep `AGENT_CONTROL_*_AGENT_NAME` in `.env` matching the agent in Galileo |
| Traces go to the wrong project | Old values exported in the shell | `env \| grep GALILEO`, then `unset` stale values |
| `SyntaxError` when pasting `python3 -c "...!r..."` | zsh history expansion of `!` | Use `repr()` instead of `!r`, or run `setopt NO_BANG_HIST` |
| Port already in use | Previous Uvicorn still running | `kill $(lsof -t -i :8010)` (or `:8011`) and restart |

### ServiceNow

| Symptom | Cause | Fix |
|---|---|---|
| HTML or redirect instead of JSON | Developer instance hibernating | Wake it from the ServiceNow Developer portal |
| `HTTP 401` | Wrong credentials or password reset | Update `SERVICENOW_USER` / `SERVICENOW_PASSWORD` |

### Galileo

| Symptom | Cause | Fix |
|---|---|---|
| Custom evaluators show `Error 2006: Python code metrics are disabled` | Code-based metrics disabled on the deployment | Ask the Galileo admin to enable them, or rebuild as LLM-as-judge metrics |
| Prompt injection (Luna) control returns `UNAVAILABLE` | Server-side model unavailable on the tenant | Use a regex-based control as a fallback |
| Evaluators show no data | Enabled after the runs | Rerun scenarios; evaluators score new traces only |
| Dashboard charts show 0% | Underlying code metrics failing (Error 2006) | Fix the metrics or hide those charts |
| `HTTP 403` from management APIs | Ingest-only token | Use a key with project access |

---

## Steps Taken During the Build

1. **Use cases:** defined procurement (P1–P8) and federated analyst (F1–F3) scenarios, covering approvals, spend caps, version governance, outages and multi-agent loops.
2. **Agents:** built the procurement workflow and three-agent federated analyst on LangGraph, with pause and resume for live approval.
3. **Integrations:** connected a real ServiceNow developer instance and mock ERP, notification and plant data services.
4. **LLM resilience:** added Gemini with local Llama fallback and simulated outages.
5. **Galileo tracing:** one tracer per stream (dev, prod, federated), fail-safe logging and correlated multi-agent traces.
6. **Agent Control:** runtime controls on every agent action, fail-closed when the control service is unreachable.
7. **Project migration:** moved to a new Galileo project, recreated streams by name and updated stream IDs for Agent Control.
8. **Use-case tagging:** added sessions, trace name prefixes, tags and metadata for P1–P8, F1–F3 and ADHOC.
9. **Diagnostics:** added probes for streams, ServiceNow, trace export and OpenTelemetry semantic conventions, plus scenario runner and smoke test scripts.

---

## Known Limitations

- **ERP, notifications and plant data are mocks.** Only ServiceNow is a real system.
- **Code-based evaluators** need Python code metrics enabled on the Galileo deployment.
- **Ambiguous custom requests** are tagged ADHOC. P3, P7 and P8 share the same request and differ only in setup.
- **Agent Control binds one agent and stream per process,** so procurement and federated run separately.
- **OpenTelemetry ingestion:** model, provider, tokens and finish reason are mapped. Request settings (temperature, max tokens) were not mapped in testing.
- **Demo data only.** All users, vendors, plants and claims are synthetic.

---

## Security Notes

- Never commit `.env`. It is excluded in `.gitignore`, and `.env.example` lists variable names only.
- Rotate any API key or password that has been shared in chat, email or screenshots.
- Mask keys, tokens and instance URLs before sharing logs or screenshots.
- Use a dedicated ServiceNow integration user with minimum permissions.
- Use synthetic data only.

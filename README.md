# Mini Agent Orchestrator

This project implements a lightweight order orchestration service in Python with FastAPI. It accepts a natural language request, turns it into an execution plan, emits workflow events, and runs mock asynchronous tools with guardrails.

## What It Does

- Exposes a single API endpoint: `POST /process`
- Parses a user request like `Cancel my order #9921 and email me the confirmation at user@example.com`
- Builds a simple execution plan with two steps:
  - `cancel_order(order_id)`
  - `send_email(email, message)`
- Executes the plan asynchronously
- Stops the workflow if order cancellation fails
- Uses the email from the user request when provided, otherwise falls back to the local database after a successful cancellation
- Supports dry-run planning without tool execution
- Returns workflow state, per-step lifecycle states, timing metadata, and an event log

## Architecture

The service is split into four small layers:

- `app/api.py`: FastAPI app and HTTP routes
- `app/planner.py`: Planner abstraction with three implementations
  - `MockPlanner`: deterministic local parser using regex
  - `OpenAIPlanner`: optional direct OpenAI API integration
  - `GeminiPlanner`: optional direct Gemini API integration
- `app/orchestrator.py`: executes the plan step-by-step, emits workflow events, tracks state, and enforces guardrails
- `app/tools.py`: mock async tool functions
- `exception/`: shared exception codes and the `OrchException` wrapper
- `tests/`: pytest coverage for database seeding, orchestration success/failure paths, and exception wrapping

### State Handling

State is kept per request and returned in the response:

- `workflow_id`: unique ID for tracing a workflow through responses, logs, and events
- `planner_used`: planner backend used for the workflow (`mock`, `openai`, or `gemini`)
- `plan`: the planner output
- `results`: execution outcome for each step
- `events`: workflow lifecycle events such as `step_started`, `db_lookup_completed`, and `workflow_completed`
- `started_at`, `completed_at`, `duration_ms`: workflow-level observability metadata

This keeps the implementation simple while making orchestration behavior visible and debuggable.

### Async Execution

The endpoint and tool functions are asynchronous:

- `cancel_order` simulates I/O with a short sleep
- `send_email` simulates email delivery with a `1` second async sleep

The current workflow is intentionally sequential because `send_email` depends on the success of `cancel_order`. The structure still supports dependency-aware async execution because steps declare `depends_on`, and the orchestrator validates dependencies before each step runs.

After `cancel_order` succeeds, the orchestrator resolves the confirmation email in this order:

- first from the user request, if the planner extracted one
- otherwise from the local SQLite database by looking up the order owner

### Handling LLM Unreliability

The planner is treated as untrusted input:

- Planner failures return a clear failure response
- OpenAI and Gemini planner output must be valid JSON and must match the expected schema
- Tool arguments are validated with Pydantic before execution
- Unsupported or malformed steps fail safely
- Missing order ownership or email data in the database fails the workflow safely

### Event Emission

The service is not built on a queue or external event bus. Instead, it emits structured workflow events as part of request execution. This makes the orchestration observable without overselling the architecture as a distributed event-processing system.

Typical event types include:

- `workflow_started`
- `step_started`
- `db_lookup_started`
- `db_lookup_completed`
- `request_email_selected`
- `step_completed`
- `step_failed`
- `workflow_completed`
- `workflow_dry_run`

### Logging And Exception Handling

The workflow now logs each major stage:

- API startup and request receipt
- planner input and plan creation
- step start, completion, and failure
- database initialization and order-to-user lookups
- tool execution for cancellation and email sending

All unexpected runtime failures are wrapped in `OrchException`, defined in `exception/orch_exception.py`. Each `OrchException` carries:

- a base enum code from `exception/exception_codes.py`
- a specific message
- traceback text when the error came from a caught exception

Step failures in API responses now also include `error_code` and `traceback` fields when applicable.

### Dry Run

Set `dry_run` to `true` in the request body to generate the plan without executing any tools. This is useful for demonstrating planner and executor separation.

## Failure Guardrails

`cancel_order` simulates a `20%` failure rate. If it fails:

- `send_email` is not executed
- The workflow returns `status: "failed"`
- The response includes the failed step and an explanatory user message

For demos, you can force the failure path by setting:

```powershell
$env:FORCE_CANCEL_FAILURE="true"
```

## Run Locally

Use the project virtual environment named `orch`.

1. Create the venv if it does not exist yet:

```powershell
python -m venv orch
```

2. Install dependencies into `orch`:

```powershell
.\orch\Scripts\python.exe -m pip install -r requirements.txt
```

3. Start the API from `orch`:

```powershell
.\orch\Scripts\python.exe -m uvicorn main:app --reload
```

4. Open the docs:

`http://127.0.0.1:8000/docs`

Note: on this machine the `orch` environment was created without the usual activation scripts such as `Activate.ps1`, so the reliable way to run the app is by calling `.\orch\Scripts\python.exe` directly.

## Example Request

```bash
curl -X POST "http://127.0.0.1:8000/process" \
  -H "Content-Type: application/json" \
  -d "{\"request\":\"Cancel my order #9921 and email me the confirmation at user@example.com\",\"dry_run\":false}"
```

## Example Success Response

```json
{
  "workflow_id": "a3a4d1a8-1b7d-4ae2-8a4f-f2bc8f49f9b0",
  "planner_used": "mock",
  "status": "success",
  "user_message": "Order cancellation workflow completed successfully.",
  "dry_run": false,
  "plan": {
    "intent": "cancel_order",
    "steps": [
      {
        "id": "step_cancel_order",
        "tool": "cancel_order",
        "arguments": {
          "order_id": "9921"
        },
        "depends_on": []
      },
      {
        "id": "step_send_email",
        "tool": "send_email",
        "arguments": {
          "order_id": "9921",
          "email": "user@example.com",
          "message": "Your order #9921 has been cancelled successfully."
        },
        "depends_on": [
          "step_cancel_order"
        ]
      }
    ]
  },
  "results": [
    {
      "step_id": "step_cancel_order",
      "tool": "cancel_order",
      "state": "success",
      "status": "success",
      "output": {
        "ok": true,
        "order_id": "9921",
        "message": "Order #9921 cancelled successfully."
      },
      "error": null,
      "error_code": null,
      "traceback": null,
      "started_at": "2026-03-19T10:00:00Z",
      "completed_at": "2026-03-19T10:00:00Z",
      "duration_ms": 200
    },
    {
      "step_id": "step_send_email",
      "tool": "send_email",
      "state": "success",
      "status": "success",
      "output": {
        "ok": true,
        "email": "user@example.com",
        "order_id": "9921",
        "message": "Your order #9921 has been cancelled successfully."
      },
      "error": null,
      "error_code": null,
      "traceback": null,
      "started_at": "2026-03-19T10:00:00Z",
      "completed_at": "2026-03-19T10:00:01Z",
      "duration_ms": 1000
    }
  ],
  "events": [
    {
      "workflow_id": "a3a4d1a8-1b7d-4ae2-8a4f-f2bc8f49f9b0",
      "type": "workflow_started",
      "step_id": null,
      "detail": "Planner created an executable workflow.",
      "state": "running",
      "timestamp": "2026-03-19T10:00:00Z"
    },
    {
      "workflow_id": "a3a4d1a8-1b7d-4ae2-8a4f-f2bc8f49f9b0",
      "type": "step_started",
      "step_id": "step_cancel_order",
      "detail": "Executing cancel_order.",
      "state": "running",
      "timestamp": "2026-03-19T10:00:00Z"
    },
    {
      "workflow_id": "a3a4d1a8-1b7d-4ae2-8a4f-f2bc8f49f9b0",
      "type": "step_completed",
      "step_id": "step_cancel_order",
      "detail": "Order #9921 cancelled successfully.",
      "state": "success",
      "timestamp": "2026-03-19T10:00:00Z"
    },
    {
      "workflow_id": "a3a4d1a8-1b7d-4ae2-8a4f-f2bc8f49f9b0",
      "type": "step_started",
      "step_id": "step_send_email",
      "detail": "Executing send_email.",
      "state": "running",
      "timestamp": "2026-03-19T10:00:00Z"
    },
    {
      "workflow_id": "a3a4d1a8-1b7d-4ae2-8a4f-f2bc8f49f9b0",
      "type": "request_email_selected",
      "step_id": null,
      "detail": "Using request-provided email user@example.com for order #9921.",
      "state": "success",
      "timestamp": "2026-03-19T10:00:00Z"
    },
    {
      "workflow_id": "a3a4d1a8-1b7d-4ae2-8a4f-f2bc8f49f9b0",
      "type": "step_completed",
      "step_id": "step_send_email",
      "detail": "Your order #9921 has been cancelled successfully.",
      "state": "success",
      "timestamp": "2026-03-19T10:00:01Z"
    },
    {
      "workflow_id": "a3a4d1a8-1b7d-4ae2-8a4f-f2bc8f49f9b0",
      "type": "workflow_completed",
      "step_id": null,
      "detail": "Workflow finished successfully.",
      "state": "success",
      "timestamp": "2026-03-19T10:00:01Z"
    }
  ],
  "started_at": "2026-03-19T10:00:00Z",
  "completed_at": "2026-03-19T10:00:01Z",
  "duration_ms": 1200
}
```

## Example Dry Run Request

```bash
curl -X POST "http://127.0.0.1:8000/process" \
  -H "Content-Type: application/json" \
  -d "{\"request\":\"Cancel my order #9921 and email me the confirmation at user@example.com\",\"dry_run\":true}"
```

## Optional LLM Planners

By default the app uses the local mock planner and does not require an API key.

### OpenAI Planner

To switch to OpenAI:

```powershell
$env:PLANNER_BACKEND="openai"
$env:OPENAI_API_KEY="your-key"
$env:OPENAI_MODEL="your-supported-model"
```

The OpenAI integration is direct and does not rely on LangChain or similar orchestration frameworks. The planner contract is simple: return valid JSON matching the expected plan schema, or fail safely before tool execution begins.

### Gemini Planner

To switch to Gemini:

```powershell
$env:PLANNER_BACKEND="gemini"
$env:GEMINI_API_KEY="your-key"
$env:GEMINI_MODEL="gemini-1.5-flash"
```

The Gemini integration is direct and does not rely on LangChain or similar orchestration frameworks. The planner contract is simple: return valid JSON matching the expected plan schema, or fail safely before tool execution begins.

## Database

The project now includes a lightweight embedded RDBMS under `db/` using Python's built-in `sqlite3` module.

- `db/schema.sql` defines the table structure
- `db/database.py` provides the connection, initialization, seeding, and order-to-user lookup helpers
- `db/init_db.py` creates and seeds the SQLite database file inside the project as `db/orchestrator.db`

### Schema

`users`

| column | type | notes |
| --- | --- | --- |
| `user_id` | `INTEGER` | primary key |
| `user_name` | `TEXT` | required |
| `email_address` | `TEXT` | required, unique |

`orders`

| column | type | notes |
| --- | --- | --- |
| `order_number` | `TEXT` | primary key |
| `user_id` | `INTEGER` | foreign key to `users.user_id` |
| `item` | `TEXT` | required |

### Existing Seed Data

The database is initialized with these fixed dummy rows.

`users`

| user_id | user_name | email_address |
| --- | --- | --- |
| `1` | `Asha Verma` | `asha.verma@example.com` |
| `2` | `Rohan Mehta` | `rohan.mehta@example.com` |

`orders`

| order_number | user_id | item |
| --- | --- | --- |
| `1` | `1` | `Wireless Mouse` |
| `2` | `1` | `Mechanical Keyboard` |
| `3` | `2` | `USB-C Hub` |
| `9921` | `2` | `Noise Cancelling Headphones` |

This means:

- user `1` owns orders `1` and `2`
- user `2` owns orders `3` and `9921`
- if the request does not include an email address, cancelling order `9921` resolves the confirmation email to `rohan.mehta@example.com`

### Initialization Commands

The API initializes and re-seeds the database on startup so the local SQLite file always exists with the expected records.

You can also initialize or re-seed it manually with:

```powershell
.\orch\Scripts\python.exe -m db.init_db
```

## Tests

Pytest tests live under `tests/` and cover:

- database schema seeding and fixed seed rows
- user-provided email taking priority over database lookup
- successful cancellation flow with database-backed email lookup
- dry-run mode
- workflow ID, event completeness, and timing metadata
- failure flow where `send_email` is skipped
- wrapped exception behavior for missing orders and unexpected lookup failures
- Gemini planner response parsing with a mocked HTTP client
- planner unreliability cases such as unsupported tools and missing required arguments

Run the suite with:

```powershell
.\orch\Scripts\python.exe -m pytest -q
```

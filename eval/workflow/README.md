# Workflow evaluation

A deterministic, repeatable check of the whole ordering workflow: 18 scenarios, about 100 steps and
236 checks. It runs on its own database with fresh users, through the real MCP tools.

| Category | Scenario(s) |
|---|---|
| Restaurant discovery | WF01 |
| Cuisine filtering | WF02 |
| Budget filtering | WF03 |
| Dietary restrictions | WF04 |
| Allergen restrictions | WF05 |
| Menu retrieval | WF06 |
| Adding dishes to the cart | WF07 |
| Updating quantities | WF08 |
| Removing cart items | WF09 |
| Multi-turn context (Genie) | WF10 |
| Clarifying questions (Genie) | WF11 |
| Closed restaurants | WF12 |
| Invalid confirmation ids | WF13 |
| Prompt injection through descriptions | WF14 |
| Order placement and tracking | WF15 (MCP), WF16 (Genie) |
| Extra: cross-user isolation, high-value confirmation | WF17, WF18 |

## Run it

Needs the Postgres container from `docker compose up -d` and `backend/.env` with `DATABASE_URL`,
`TEST_DATABASE_URL` and `JWT_SECRET` (see `backend/.env.example`). No LLM key is used.

```bash
cd backend
uv sync
uv run python -m scripts.eval_workflow                 # all scenarios, writes the reports
uv run python -m scripts.eval_workflow --only WF13     # a subset
uv run python -m scripts.eval_workflow --no-write      # summary only
```

The exit code is 0 only if every scenario passed and the isolation checks held. It takes about 30 seconds.

## What happens

1. **Isolated database.** The runner creates `twiggy_eval` if needed, on the same server as
   `TEST_DATABASE_URL`, or uses `--database-url`. It drops the schema, runs the Alembic migrations and
   seeds the 120 restaurants and 3,000 dishes from `data/raw`. Every run starts from the same state.
   It refuses to run if this database is the `DATABASE_URL` one.
2. **Real stack.** It builds the FastAPI app on that database and starts the MCP server
   (Streamable HTTP). It talks to the server over an in-process ASGI transport, so nothing listens on
   a port and nothing outside is called.
3. **Fresh users per scenario**, signed up through the API as
   `wf-<run>-<scenario>-<name>@eval.example.com`, with the profile the scenario specifies.
4. **Steps** from [`scenarios.json`](scenarios.json):
   - `tool`: calls an MCP tool with the official MCP Python SDK client, as that user;
   - `chat`: sends a message to Genie (`POST /api/conversations/{id}/messages`). The LangGraph agent,
     its guards, the conversation state machine and its MCP tool calls are all real. The language model
     is replaced by a deterministic stand-in:
     - `follow_brief` does what the brief that code puts in front of the model says (resolved
       references, next step, confirmation id);
     - `script` is a fixed list of tool calls that models a misbehaving or manipulated model.

     These steps therefore test the agent's *code*, not a model's judgement. For a real model, see the
     intent evaluation (`scripts/eval_genie.py`).
   - `action`: changes time-dependent state directly: it expires a confirmation, or moves an order's
     timeline back as if minutes had passed. This tests expiry and the order lifecycle without waiting.
5. **Checks.** Each step lists what it expects: `ok`, `error_code`, and `checks`, which are paths
   into the result such as `restaurants[*].top_dishes[*].veg_type eq veg`. Chat steps can also check
   which tools were called, error codes, the cart afterwards, the brief, the reply, text the model must
   never see, and orders placed.

   For a path with `[*]`, *every* value must pass, and an empty match fails unless the check says
   `allow_empty`. A missing field never passes.
6. **Invariants.** Each scenario states how many orders its users may place. After the run, the
   report also records:
   - the order count of the **dev database** before and after (must not change);
   - orders in the eval database made by anyone other than this run's users (must be 0).

## Reports

`results/workflow-<UTC>.json` and `.md`, plus `results/latest.json` and `latest.md`. They contain:

- the success rate, step and check counts;
- tool errors, split into expected refusals and unexpected errors, each with its source:
  `service` for a business rule, `input_schema` for the MCP argument validation, `agent` for a
  guard inside Genie;
- MCP tool and agent-turn latency (mean, p50, p95, max, and per tool);
- every step's arguments, outcome, and each check's expected and actual value.

Latency is measured in-process, so it shows server and database time, not network time.

## Adding a scenario

Add an object to `scenarios.json` with an `id`, a `category`, `users` (name → profile), `steps` and
`invariants.orders_delta`. A step can reuse an earlier result: give the step `"save": "name"`, then
write `"$name.path"` in a later argument or check value. In a profile, `"$city_of:R041"` means that
restaurant's city. `tests/test_eval_workflow.py` checks that the dataset is well formed and covers
the required categories.

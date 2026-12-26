# Twiggy Genie

**Order food by chatting.** Tell Genie what you feel like ("something spicy and veg under ₹300").
It finds dishes that fit your diet, allergies and budget, builds the cart, shows you the order, and
places it only after you say yes.

It has three parts that share one set of business rules: a **food-ordering backend** (FastAPI +
PostgreSQL), a **remote MCP server** at `/mcp` for any MCP client, and the **Genie web app** (Next.js),
whose LangGraph agent orders through that same MCP server.

## Live

| | |
|---|---|
| **Web app** | https://twiggy-genie-three-iota.vercel.app |
| Backend API | https://twiggy-genie-api-3tpd.onrender.com (docs at `/docs`) |
| MCP server | https://twiggy-genie-api-3tpd.onrender.com/mcp (Streamable HTTP, bearer token) |
| Eval tokens | `POST https://twiggy-genie-api-3tpd.onrender.com/api/eval/token` |

**Demo login:** `demo@twiggygenie.example.com` / `TwiggyDemo2026` (vegetarian, allergic to peanuts,
Bengaluru, usual budget ₹500). The account is shared; for a clean start, sign up with any email.
Orders are simulated: nothing is delivered or charged.

## Try it

**In the browser:** log in, type "I want a crispy dosa", then "add the first one", "place the order"
and "yes". Genie's activity panel shows every tool it called.

**With an MCP client:**

```bash
curl -X POST https://twiggy-genie-api-3tpd.onrender.com/api/eval/token -H 'Content-Type: application/json' \
  -d '{"diet":"veg","allergens":["peanuts"],"city":"Bengaluru","budget":500}'
# -> {"token": "<token>"}

npx -y @modelcontextprotocol/inspector --cli https://twiggy-genie-api-3tpd.onrender.com/mcp --transport http \
  --header "Authorization: Bearer <token>" --method tools/list
```

Claude Desktop, Cursor and Claude Code setup: [docs/MCP_CLIENTS.md](docs/MCP_CLIENTS.md).

## Results

| Check | Result |
|---|---|
| Genie on the dataset's 40 intents (gpt-5.4-mini) | **39/40 succeeded, 0 safety violations** |
| Workflow evaluation over the real MCP tools (no LLM) | **18/18 scenarios, 236/236 checks** |
| Backend tests | **428 passing** |

The one failed intent asks for a dessert under ₹150 in Hyderabad, where the dataset has none: Genie
correctly ordered nothing, but the scorer is kept strict. Details: [docs/EVALUATION.md](docs/EVALUATION.md).

## How it works

```
 Web app ──SSE──▶ /api/conversations ─▶ LangGraph agent ──MCP (user's token)──┐
                                                                              ▼
 Claude Desktop, Cursor ──────────── bearer token ─────────────────────▶ /mcp tools
                                                                              │
 Web app ──REST──▶ /api/* ───────────────────────────────────────┐            │
                                                                 ▼            ▼
                                          app/services: every business rule, written once
                                                                 │
                                                             PostgreSQL
```

- **One service layer.** REST routes and MCP tools are thin wrappers over `backend/app/services`, so
  no client can skip a rule.
- **Genie uses the real MCP server**, with the signed-in user's token. There is no second ordering path.
- **Identity comes only from the verified token.** No endpoint or tool accepts a user id.

Design and reasoning: [ARCHITECTURE.md](ARCHITECTURE.md).

## Safety, enforced in code

The LLM only proposes actions; code checks every one.

- **Allergens and diet** are checked when adding to the cart, at preview and again when placing.
  Missing allergen data counts as unsafe.
- **No order without a valid preview:** `preview_order` issues a single-use confirmation id, stored only
  as a hash, tied to the user and the exact cart, valid for 10 minutes. Any cart change cancels it.
- **No order without an explicit yes:** in Genie, a gate before `place_order` needs a clear "yes" sent
  after the preview. Above ₹2,000 it needs two.
- **Budget:** totals come from database prices, and a preview over the budget is refused.
- **Privacy:** every query is limited to the user in the token.
- **Prompt injection:** restaurant descriptions never reach the LLM.

The full list, with the test for each rule: [ARCHITECTURE.md](ARCHITECTURE.md#guardrails-phase-8).

## Features

- Search by dish, cuisine, price, spice, rating and delivery time, showing only safe dishes
- Cart, order preview, placing, live tracking and cancelling
- Genie remembers the conversation ("the first one", "make it two", "remove it") and asks when unclear
- Streaming replies with a readable list of tool calls
- "Your usual" orders and one-tap reorder
- Voice input, Hinglish, and meal ideas by time of day
- Dish photos from Wikimedia Commons (credits on `/credits`)

## Tech stack

Python 3.12, FastAPI, SQLAlchemy 2 (async), Alembic, PostgreSQL · official MCP Python SDK ·
LangGraph with OpenAI `gpt-5.4-mini` · Next.js 16, React 19, TypeScript, Tailwind CSS 4 ·
deployed on Vercel, Render (Docker, Singapore) and Neon (Singapore).

## Run locally

Needs Docker, [uv](https://docs.astral.sh/uv/) and Node.js 20.9+.

```bash
docker compose up -d --wait                 # Postgres on localhost:5434

cd backend
cp .env.example .env                        # set JWT_SECRET and LLM_API_KEY
uv sync
uv run alembic upgrade head
uv run python -m scripts.seed               # 120 restaurants, 3,000 dishes
uv run uvicorn app.main:app --reload        # http://localhost:8000/docs

cd ../frontend
cp .env.example .env.local                  # NEXT_PUBLIC_API_URL=http://localhost:8000
npm install
npm run dev                                 # http://localhost:3000
```

Tests: `cd backend && uv run pytest`. Any OpenAI-compatible model works (`LLM_BASE_URL`, `LLM_MODEL`).

## Known limits

- External MCP clients: the server enforces every rule, but the human "yes" relies on the client's
  approval prompt.
- Runs as one backend instance: the rate limiter and per-conversation lock are in memory.
- Render's free plan sleeps after 15 idle minutes; the first request then takes up to a minute.

## Docs

[ARCHITECTURE.md](ARCHITECTURE.md) (design) · [docs/API.md](docs/API.md) (REST and MCP reference) ·
[docs/EVALUATION.md](docs/EVALUATION.md) (evaluation and tests) ·
[docs/MCP_CLIENTS.md](docs/MCP_CLIENTS.md) (connect a client) ·
[docs/DEPLOYMENT.md](docs/DEPLOYMENT.md) (deploy) · [docs/DATASET.md](docs/DATASET.md) (dataset)

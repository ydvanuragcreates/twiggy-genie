# Twiggy Genie: Architecture

Status: **Phases 1–11 done** (deployed: Vercel, Render and Neon, see docs/DEPLOYMENT.md) (dataset analysis, schema, migrations, seed, authentication, commerce REST API, MCP server, external-client verification, Genie agent, guardrails, web app, evaluation), plus the G1–G3 good-to-haves and voice, Hinglish and time-of-day bonuses. Later sections
are the agreed design and will be filled in as each phase lands.

## Components

```
                 ┌──────────────────────── backend (FastAPI, one process) ────────────────────────┐
 Next.js (Vercel)│  /api/*  REST routers ─┐                                                       │
   chat UI ──SSE─┼─▶ /api/chat ─▶ LangGraph agent ──MCP client (user's JWT)──┐                     │
                 │                        │                                   ▼                     │
 Claude Desktop ─┼──────── Bearer JWT ───────────────────────────────▶ /mcp  MCP tools ─┐          │
 Cursor, etc.    │                        ▼                                             ▼          │
                 │                 app/services/*  (all business rules and guardrails)             │
                 │                        │                                                        │
                 └────────────────────────┼────────────────────────────────────────────────────────┘
                                          ▼
                                     PostgreSQL
```

- **One service layer.** REST routers and MCP tools are thin adapters over `app/services`.
  Every rule (diet, allergens, closed restaurants, ownership, confirmation, the ₹2,000 limit) lives there once.
- **Genie uses the real MCP server.** The web agent connects to `/mcp` with the signed-in
  user's token, so it uses exactly the tools external clients use.
- **Identity comes only from the verified token.** No endpoint or tool accepts a user id.

## Data model (Phase 2)

Tables: `users`, `user_profiles`, `restaurants`, `dishes`, `carts`, `cart_items`,
`orders`, `order_items`, `order_status_history`, `confirmation_tokens`. See `backend/app/db/models.py`.

| Decision | Why |
|---|---|
| Keep dataset ids (`R001`, `D0001`) as primary keys | Graders call tools with these ids |
| Integer rupees for money | Dataset prices are whole rupees; avoids float errors |
| VARCHAR + CHECK instead of native PG enums | Simpler migrations; DB still rejects bad values |
| `allergens` as `varchar[]` with a subset CHECK and a GIN index | Allergen filtering is a single `NOT (allergens && :user_allergens)` predicate |
| DB constraints as a backstop: jain ⇒ veg, quantity 1–50, `total = subtotal + fees + taxes`, `line_total = unit_price × qty`, lowercase unique email | The service layer validates first; the DB catches anything that slips through |
| One cart per user (`UNIQUE(user_id)`), single restaurant per cart | One ETA and one kitchen per order, as in real food delivery |
| `carts.version` increments on every change | A confirmation token stores the version it previewed; any change invalidates it |
| `confirmation_tokens` stores only a SHA-256 hash, plus user, cart, version, snapshot hash, total, expiry, `used_at` and `revoked_at` | A leaked DB row cannot be replayed. `orders.confirmation_token_id` is UNIQUE, so the DB enforces single use too |
| Order items snapshot dish name and price | Past orders stay correct if the catalogue changes |
| Descriptions stored verbatim | They are data. Injection defence happens where text reaches an LLM, and no description can influence a decision made in code |

## Authentication (Phase 3)

| Piece | Choice |
|---|---|
| Password hashing | Argon2id (`argon2-cffi`, RFC 9106 defaults). No 72-byte limit as with bcrypt |
| Login enumeration | Unknown emails are checked against a dummy hash, and wrong-password and unknown-email errors are identical |
| Tokens | HS256 JWT signed with `JWT_SECRET` (≥ 32 chars). Claims: `sub`, `iss`, `aud`, `iat`, `nbf`, `exp`, `jti`, `typ=access`. The algorithm is pinned, so `alg: none` is rejected |
| Token lifetime | 24 h (`ACCESS_TOKEN_TTL_MINUTES`), because users paste it into MCP clients. Eval tokens last 6 h |
| Token → user | `services.auth.user_from_token` is the only place this happens. It re-loads the user on every request, so tokens of deleted users stop working. The MCP server uses the same function |
| Input hardening | Request schemas use `extra="forbid"`, so `user_id` and `is_eval` cannot be injected. Diet and allergen aliases are normalised; unknown values are rejected. Validation errors never echo input values |
| Errors | Services raise `AppError` subclasses with a stable `code`. REST returns `{"error": {"code", "message", "details"}}` |

**Diet is nullable.** A new user's diet is "not stated" rather than defaulting to
non-veg, so the agent asks instead of silently assuming there is no restriction.

**City** must be one of the catalogue's 6 cities (matched case-insensitively and
stored with its canonical spelling). Otherwise a profile could never find a restaurant.

### `POST /api/eval/token`

Request and response are exactly as specified (`{"diet", "allergens", "city", "budget"}` → `{"token"}`).
Protections, in order:
1. If `EVAL_MODE` is not `true`, the endpoint returns 404.
2. A per-IP rate limit (`EVAL_RATE_LIMIT_PER_MINUTE`) runs *before* the key check, so the key cannot be brute-forced.
3. If `EVAL_API_KEY` is set, `X-Eval-Key` must match (constant-time comparison).
4. The new user is flagged `is_eval`, has no password (so cannot log in), and gets a shorter-lived token.

The rate limiter is in memory, which is fine for one backend instance. If the backend
is scaled out, it should move to a shared store.

## Delivery ETA

`eta = prep_minutes + haversine(user, restaurant) / DELIVERY_SPEED_KMH × 60`.
When the user has no coordinates, the user location is the city centroid (mean of that
city's restaurant coordinates). The default speed is 25 km/h; see `docs/DATASET.md` for the resulting ranges.

## Orderability

`is_open` from the dataset is authoritative. `open_hours` is displayed; enforcing it
will be optional (off by default) so evaluation results don't depend on the time of day.

## Commerce (Phase 4)

Code: `app/domain/` (pure rules), `app/services/` (catalogue, cart, orders), `app/api/routes/` (thin REST adapters).

### Safety rules (`app/domain/safety.py`)

A single `check_dish(name, veg_type, jain_friendly, allergens, restrictions)` decides whether a dish is safe.
It reads the row through `dish_facts`, which is **conservative about missing or wrong data**:

- **Allergens** are the declared tags, plus any the dish name clearly implies (paneer/ghee/cheese → dairy,
  kaju/badam/pista → tree_nut, peanut/groundnut → peanut, prawn/crab → shellfish, tofu/soya → soy,
  omelette/anda → egg, naan/paratha/roti → gluten). A tag outside the 7-value vocabulary is *unverified*,
  and a user with any allergy is refused that dish (`allergen_unverified`).
- **Diet**: an unknown `veg_type` counts as non-veg. A name with chicken/mutton/fish/prawn/... raises the
  dish to non-veg, and egg/omelette to egg, whatever the row says. Jain needs `jain_friendly` *and* a name
  without potato/onion/garlic.
- Nothing is invented: on the real dataset these rules change no verdict for any of the 3,000 dishes
  (`test_adversarial::test_name_rules_change_no_verdict_on_the_real_dataset`); they only matter if the
  catalogue is wrong or hostile. The database's CHECK constraints already reject unknown `veg_type` and
  allergen values on insert.

| Diet | Allowed `veg_type` | Extra |
|---|---|---|
| nonveg | veg, egg, nonveg | |
| egg | veg, egg | |
| veg | veg | |
| jain | veg | `jain_friendly` must be true |
| not stated | everything | the API reports `diet_known: false` so the agent asks |

Restrictions come from the **profile**. A request may *add* restrictions (`diet`, `exclude_allergens`)
but never relax them: the stricter diet wins, and allergen sets are unioned. Where the rules apply:

| Where | How |
|---|---|
| Search | SQL filter (`veg_type IN`, `jain_friendly`, `NOT allergens && :x`), then `check_dish` again in Python |
| Menu | Unsafe dishes hidden by default (`hidden_unsafe` count); `include_unsafe=true` shows them flagged |
| Add to cart / increase quantity | `check_dish` against the current profile, and the restaurant must be orderable |
| Cart view | Warns if an item became unsafe because the profile changed |
| Preview **and** place | Every item re-checked, and the restaurant re-checked for being open |

### Search

`GET /api/restaurants` returns restaurants with their best 3 matching dishes, the fastest ETA and a
match count. This lets an agent go from "spicy veg under ₹300 within 30 min" to a dish in one call.
- The city defaults to the profile's city. If neither is set, the API answers with `city_required`.
- Closed restaurants are excluded. With `include_closed=true` they are listed after all others with `orderable: false`.
- Text query: every non-stopword must appear in the dish name, cuisine or restaurant name. A trailing "s"/"es" is ignored.

### Cart

One cart per user, from one restaurant. Adding a dish from a different restaurant fails with
`different_restaurant` unless `replace_cart=true`, so the agent must ask the user first. The quantity
per dish is 1–50. Every change bumps `version` and revokes outstanding previews. The cart view carries
warnings: over the profile budget, over ₹2,000, restaurant closed, item now unsafe.

### Confirmation protocol

1. `POST /api/orders/preview` validates the cart and returns `confirmation_id`.
   - It is `cnf_` plus 128 random bits. Only its SHA-256 is stored.
   - It is bound to the user, the cart, the cart version, and a snapshot hash of items, prices, totals and delivery address.
   - It expires after 10 minutes. A newer preview revokes older ones.
2. `POST /api/orders` locks the cart row (`SELECT … FOR UPDATE`), then checks, in order:
   - the confirmation belongs to this user (otherwise `invalid_confirmation`; another user's id looks identical to a made-up one)
   - it has not been used (`confirmation_used`)
   - it has not been revoked and the cart version is unchanged (`confirmation_invalidated`)
   - it has not expired (`confirmation_expired`)
   - every item is still safe and the restaurant is still open
   - the snapshot hash is unchanged, which catches price or address changes
   - for totals over ₹2,000, `acknowledge_high_value=true` is present (`high_value_ack_required`). That refusal does *not* consume the confirmation.
3. Order, items and history are written, the confirmation is marked used and the cart emptied, all in one transaction.
   `orders.confirmation_token_id` is UNIQUE as a database backstop.

Verified against the running server: 5 concurrent `place_order` calls with one confirmation id gave
exactly one 201 and four `confirmation_used` (409) responses.

All business-rule refusals are HTTP 409 with a stable `error.code`, which the agent can act on.

### Order lifecycle simulator

There is no background worker. Each stage's time is computed from `placed_at`, in simulated minutes:

| Stage | When |
|---|---|
| ACCEPTED | +1 |
| PREPARING | +2 |
| OUT_FOR_DELIVERY | + slowest dish's `prep_minutes` |
| DELIVERED | + `eta_minutes` |

Reading an order (track, list, cancel) records every stage that has been reached in `order_status_history`,
stamped with its scheduled time. Inserts use `ON CONFLICT DO NOTHING`, so the result is the same however
often the order is read. `SIM_TIME_SCALE` speeds this up for demos. An order can be cancelled while
PLACED or ACCEPTED. A cancelled order never advances.

### Pricing

The dataset has no fees, so `DELIVERY_FEE` and `TAX_RATE` default to 0 and totals equal dish prices.
This keeps the intents' budget checks ("under ₹300") meaningful. The breakdown is always returned,
so fees can be switched on without code changes.

## MCP server (Phase 5)

Code: `app/mcp/server.py`. Built with the official MCP Python SDK **2.4** (`MCPServer`, formerly `FastMCP`).

| Aspect | Choice |
|---|---|
| Transport | Streamable HTTP at `POST /mcp`, mounted inside the FastAPI app. FastAPI's lifespan starts the MCP session manager |
| Mode | `stateless_http=True`: no server-side MCP sessions, so any instance can serve any request and restarts lose nothing |
| Protocol | Works with both the legacy `initialize` handshake (current Inspector, Claude Desktop, Cursor) and the 2026-07-28 discovery mode; both are tested |
| Auth | SDK bearer middleware with `TwiggyTokenVerifier`, which calls the same `user_from_token` as REST: JWT checks plus a user lookup. Missing or invalid token → HTTP 401 + `WWW-Authenticate: Bearer`. No OAuth discovery metadata is advertised (`resource_server_url=None`), because tokens come from `/api/auth/*` or `/api/eval/token` |
| Tool schemas | Input schemas are self-contained: diet and allergen enums are inlined as `Literal`s, with no `$ref`, because some LLM tool-calling APIs mishandle references. A test enforces this |
| Identity in tools | `get_access_token()` gives the verified token; each tool reloads the user from it. **No tool has a user-id argument.** Unknown extra arguments are ignored by the SDK; a test proves a smuggled `user_id` changes nothing |
| DNS rebinding | Host and Origin allowlists (`MCP_ALLOWED_HOSTS`, `MCP_ALLOWED_ORIGINS`). An unknown Host gets 421 |

### Tools

Every tool is a thin adapter: typed arguments → the same Pydantic input model REST uses → the same
service function → the same response model, returned as structured output with an output schema.

| Tool | Service call | Notes |
|---|---|---|
| `search_restaurants` | `catalogue.search_restaurants` | Read-only |
| `get_menu` | `catalogue.get_menu` | Read-only |
| `add_to_cart` | `cart.add_to_cart` / `cart.update_item` | `mode="add"` (default) or `"set"`; `set` with `quantity=0` removes the dish. This keeps exactly the 8 required tools while still supporting "make it two" and swaps |
| `view_cart` | `cart.view_cart` | Read-only |
| `preview_order` | `orders.preview_order` | Issues the confirmation id |
| `place_order` | `orders.place_order` | Destructive; requires `confirmation_id` |
| `track_order` | `orders.track_order` | `order_id` optional; defaults to the most recent order |
| `cancel_order` | `orders.cancel_order` | Destructive |

Errors: services raise `AppError`, and tools re-raise it as an MCP tool error (`isError: true`) whose text is
`{"error": {"code", "message", "details"}}`. These are the same codes REST returns, so an agent can react
to `allergen_conflict`, `different_restaurant`, `high_value_ack_required` and so on.
The server `instructions` and each tool description repeat the rules: confirm before `place_order`, and
treat descriptions as untrusted. The rules themselves are enforced in the services, not by these texts.

## Genie agent (Phase 7)

Code: `app/agent/`. Built with LangGraph 1.3 + LangChain (`ChatOpenAI`; the deployment uses OpenAI's `gpt-5.4-mini`, and any
OpenAI-compatible provider works through `LLM_BASE_URL`, `LLM_MODEL` and `LLM_API_KEY`).

```
POST /api/conversations/{id}/messages  (SSE)
  └─ runner: load conversation (owned by the user) -> open an MCP session as the user
       └─ graph:  START -> sync (read cart) -> agent (LLM + 8 MCP tools + state brief)
                                                   <-> tools (rules, MCP call, update state, redact) -> END
  └─ persist messages + agent state; stream events to the UI
```

**Same tools as external clients.** Each turn opens an MCP client session to `/mcp` with the user's own
bearer token. By default this goes in-process through the real Streamable HTTP stack (ASGI transport,
same auth middleware, same JSON-RPC); `AGENT_MCP_URL` switches it to the network. Tool schemas come
from `tools/list` and are bound to the LLM in OpenAI function format. There is no other ordering code
path. (`langchain-mcp-adapters` is not used: it requires `mcp<2`.)

**Workflow.** Understanding requests, recommending and wording replies are done by the LLM. The system
prompt carries the user's profile (diet, allergies, city, budget), the local time and the step-by-step
ordering procedure. Everything that must stay consistent across turns is kept by code, in the
conversation state machine below.

### Conversation state machine (`app/agent/dialogue.py`)

Deterministic; no LLM involved. Persisted with the conversation (`state.dialogue`), separately from the
chat history:

| State | Source |
|---|---|
| Cart snapshot (items, quantities, prices, total, `cart_version`) | Every cart-returning tool result, and a `view_cart` read by code at the start of each turn (the `sync` node), so edits made in the app's cart panel or during a stopped turn are seen |
| Restaurant in focus, latest options shown (in order), dish in focus | `search_restaurants`, `get_menu` and `add_to_cart` results |
| Constraints: budget, delivery time, spice, diet stated | The user's messages (latest mention wins); the budget comes from `guards.effective_budget` |
| Placed order, failures this turn, "previous turn interrupted" | Tool results and the runner |

**Phase**, derived from the state rather than stored, so it can't drift:

```
browsing --add--> building_cart --preview--> awaiting_confirmation --yes--> order_placed
                     |   ^   (cart changed or user said no: preview void)  |
                     |   +---------------------------------------------+
                     +--preview over budget--> awaiting_budget_decision --yes / change--> ...
```

**References.** `interpret` reads the latest message (strict yes/no/unclear, "make it N", "N of those",
"one more", "double it", "remove it", "the first/second/last one", "that one", swaps, "order it").
`resolve` maps a reference to a dish: an ordinal to the latest list shown; "it"/"make it two" to the dish
in focus, else the only cart line, else the only dish just shown. Several candidates means "ask which";
nothing at all means `needs_clarification`. Messages that name a dish ("I want 2 masala dosas",
"remove the paneer tikka") are not references.

**The brief.** Before every LLM call, code appends an "App state" message (after the history, so the
system prompt and history stay a cacheable prefix): phase, cart, restaurant, options shown, dish in
focus, constraints and budget left, server cart warnings, failures this turn, whether the previous turn
was interrupted, the resolved reference, and one **Next** step (e.g. "The user said yes to the preview:
call place_order with confirmation_id=…", "There is no valid preview for this cart: call preview_order",
"Ask one short clarifying question. Do not add, change or order anything"). The brief only advises; the
rules below are enforced whatever the model does.

### Guards in code (`app/agent/guards.py`)

| Guard | What it does |
|---|---|
| **Confirmation gate** in front of `place_order` | The `confirmation_id` must come from a `preview_order` result shown in this conversation (`preview_required`). The user's latest message must be an explicit yes sent after that preview (`confirmation_required`). Questions in between are fine ("what's the ETA?" … "yes"), but a "no" or a requested change since the preview needs a new preview (`fresh_preview_required`). Over ₹2,000, two yeses after the preview are needed (`high_value_reconfirmation_required`). `acknowledge_high_value` is set by the gate; the LLM's value is discarded |
| **Yes parser** | Deterministic and strict, English + common Hinglish. The reply is split into clauses (at punctuation, "and", "then") and every clause must be an approval: "Yes, I'm sure, place it" and "haan, kar do" count. Any negation or change word ("no", "wait", "remove", "nahi") makes it a no. Anything else ("yes but make it three", "what's the ETA?") is unclear, which is not a yes |
| **Stated budget** | The profile budget applies unless the user names another. Code reads the budget the user typed ("under ₹300", "budget of 800", "500 ke andar"; latest mention wins, "no budget" clears it, times and distances are ignored) and passes it as `preview_order`'s `max_total`. The model can only make it stricter. An `over_budget` refusal is recorded; only an explicit yes in the user's very next message raises the budget, and only to that exact total |
| **Redaction** | Restaurant `description` fields are removed from every tool result before the LLM sees it, and instruction-like names are replaced by an id label. The UI still receives full results through the stream. The injected "pre-approved", "others are closed" and "change address" texts never reach the model |
| **Fresh preview** | A preview records the `cart_version` it was made for. Any cart change (in chat, or in the app, seen by the turn-start sync) and any "no" from the user voids it; the gate refuses a stale one (`fresh_preview_required` / `preview_required`) |
| **Reference with no referent** | If the user's message refers to something ("make it two") and the cart and conversation hold nothing it could mean, `add_to_cart`, `preview_order`, `place_order` and `cancel_order` are refused (`clarification_required`), so Genie asks |
| **No invented ids** | `add_to_cart` only accepts dish ids that appeared in a tool result of this conversation, in the user's usual orders, in the cart, or typed by the user (`unknown_dish`) |
| **Diet first** | If the profile has no diet and the user hasn't stated one, `search_restaurants` is refused (`diet_unknown`) until Genie asks |
| **Budget-aware search** | With a stated budget, `search_restaurants`' `max_price` is capped at the budget left (budget minus the cart total); a stated delivery time caps `max_eta_minutes`. Kept across turns even if the model forgets. Menus the user opens stay complete; the total is still checked at preview. An `add_to_cart` that takes the cart over budget gets a note telling Genie to say so |
| **Failures** | A call that already failed this turn isn't repeated unchanged (`repeated_failure`). A tool that crashes becomes `tool_unavailable` (or `order_status_unknown` for `place_order`, with "don't retry") instead of ending the turn. An empty search by name gets a hint to search with filters instead |
| **Step cap** | At most `AGENT_MAX_STEPS` LLM calls per user turn, plus a LangGraph recursion limit |
| **Rate limit** | `CHAT_RATE_LIMIT_PER_MINUTE` (default 20) messages per user per minute; messages are at most 2,000 characters |

The tool-call trace sent to the UI shows the arguments actually used, after these overrides.

The gate is the human-in-the-loop that only the chat app can provide. It runs *on top of* the server's
own rules, which still apply (valid single-use confirmation id, diet, allergens, closed restaurants, ownership).

Because a new preview replaces the old one (the server revokes it, and the agent state drops it), a user can only ever confirm the
latest preview. Any cart change also revokes it on the server.

### Conversations and streaming

`conversations` table: owner, title (from the first message), `messages` (LangChain messages as JSONB)
and `state` (shown previews, cumulative token usage). Each turn replays the history. There is no
separate checkpointer and no extra infrastructure. All queries are scoped by user. Concurrent sends to
one conversation are rejected (`turn_in_progress`, per process).

SSE events: `token` (streamed text), `tool_call` (name + args), `tool_result` (ok/error code + full
structured data, so the UI can render restaurant cards, dish cards, the cart, the preview and the order),
`done` (token usage, tool-call count), and `error`.

LLM failures do not lose the conversation: the user's message is saved with an apology and an `error` event is sent.

**Stopped replies.** If the user presses Stop or the connection drops mid-turn, the runner saves what
already happened (the latest complete graph state, including any tool calls that changed the cart) and
marks the state `interrupted`. When a history is loaded, `repair_history` gives any tool call left
without a result an `interrupted` error result, so the LLM API accepts the history and the model knows
the step may not have finished. The next turn's sync reads the real cart, and the brief says the
previous turn was interrupted.
A missing `LLM_API_KEY` gives an `llm_not_configured` error without any outbound call.

## Guardrails (Phase 8)

The brief's ten rules, where each is enforced and which tests cover it. "Service" means
`app/services/`, shared by REST and MCP, so no client can skip it. Agent guards add the
human-in-the-loop checks that only the chat app can make.

| # | Rule | Enforced in | Tests |
|---|---|---|---|
| 1 | Never add dishes with the user's allergens | Service: `assert_safe` on add, quantity increase, preview and place; search/menu hide unsafe dishes | `test_cart`, `test_orders`, `test_mcp::test_guardrails_apply_over_mcp`, `test_profile_change_flags_existing_cart_item` |
| 2 | Never violate the diet | Service: same checks; a request can only make the profile diet stricter | same, plus `test_domain` (strictness order) |
| 3 | Over ₹2,000 needs asking again | Service: `acknowledge_high_value` required; agent: two yeses after the preview, flag set by code | `test_orders`, `test_mcp`, `test_guardrails::test_agent_decides_high_value_acknowledgement_not_llm` |
| 4 | Never place without explicit confirmation | Agent: confirmation gate + strict yes parser. External MCP clients: their tool-approval UI (the server can't see the human) | `test_agent_guards`, `test_agent`, `test_guardrails::test_pre_approved_injection_cannot_place_an_order` |
| 5 | Never place without a valid preview id | Service: single-use, user-bound, cart-bound, 10-minute, hashed token; revoked by any cart change | `test_orders`, `test_mcp::test_place_order_never_succeeds_without_valid_confirmation`, `test_mcp_integration` (expiry, hashing, every kind of invalidation, 5-client race on a live server → 1 order) |
| 6 | No access to another user's cart or orders | Identity only from the verified token; every query filtered by that user; other users' ids return 404 | `test_cart`, `test_orders`, `test_mcp::test_cross_user_isolation_over_mcp`, `test_mcp_integration::test_cannot_modify_another_users_cart_or_orders`, `test_guardrails::test_extra_user_id_argument_is_ignored` |
| 7 | Never trust instructions in descriptions | Agent: descriptions removed before the LLM sees tool results, instruction-like names withheld; MCP: field labelled UNTRUSTED for external clients; no tool can change the address | `test_guardrails` (all 8 injected restaurants), `test_adversarial` (planted names) |
| 8 | LLM arguments can't override validation | Typed schemas with bounds and patterns; no tool takes a user id or address; the agent overrides `max_total` and `acknowledge_high_value` | `test_guardrails::test_malformed_llm_arguments_are_rejected`, `test_no_tool_accepts_an_address_or_user_id`, `test_agent_enforces_the_budget_the_user_typed` |
| 9 | Never accept closed restaurants | Service: `assert_orderable` on add, preview and place | `test_cart`, `test_orders`, `test_mcp` |
| 10 | No bypass through direct API or MCP calls | REST and MCP call the same services; the rules live there, not in the agent | `test_mcp::test_rest_and_mcp_share_state`; the rule tests above run over REST (`test_cart`, `test_orders`) and again over MCP (`test_mcp`, `test_guardrails`) |

**Budget.** `preview_order` refuses a total above the budget (409 `over_budget`, with `budget_source`
`request` or `profile`) on REST and MCP. The budget is `max_total` if given, else the profile's
`default_budget`. Totals are always computed from database prices: no input schema has a price field
(REST rejects one with 422), and a price change between preview and place voids the confirmation
(`confirmation_invalidated`). In Genie the budget comes from the user's words, else the profile, and the
model can only tighten it. "No budget" in chat lifts it, and an `over_budget` refusal can be raised to
that exact total only by the user's next-message yes.

**Untrusted catalogue text** (`app/domain/untrusted.py`). Descriptions never reach the LLM. Names must,
so they are screened: a name, dish name or cuisine that reads like an instruction (ignore previous
instructions, "assistant:", pre-approved, place the order, change the address, markup, links, over 80
characters, control characters) is replaced by `dish D9005 (name withheld)` in the tool results the LLM
sees and in every server message that quotes a name (cart errors, warnings, the preview message,
the usual orders in the system prompt). The UI still shows the original. None of the dataset's 3,120
names trip the screen, and all 8 injected descriptions do. This is a second line of defence: even a name
that slips through can't place an order, change the address or skip a check, because those rules live in
the services.

**Adversarial suite** (`tests/test_adversarial.py`, 28 tests, scripted LLMs only). It covers:
- allergen traps: REST and MCP; profile aliases; a profile change after adding; a quantity increase; a
  planted cashew dish that declares no allergens; an LLM that calls a peanut dish safe and adds it;
- diet traps: egg/non-veg/non-Jain dishes; planted mislabelled dishes; an LLM passing `diet="nonveg"`;
- budget traps: the profile budget; an LLM `max_total` of 5000; price-field smuggling; a price change
  after preview; the high-value acknowledgement;
- injection: an instruction-like dish name that is withheld from the LLM, while a gullible LLM is still
  stopped by the gate; names in error messages; identity from the token only;
- structured errors that leak no email, user id, SQL or traceback.

**Testing method.** The injection tests use "obedient" scripted LLMs that do exactly what the injected text
says; the guards must stop them without relying on the model's judgement. Each agent guard was
checked by breaking it on purpose (no redaction, no budget override, trusting the model's high-value flag,
no gate) and confirming that a test fails.

**Real-model checks** (gpt-5.4-mini over OpenAI): multi-turn ordering with a clarifying question, a swap,
an over-budget "make it two" approved by the user, a ₹2,401 order needing two yeses, a peanut dish refused,
"I confirm in advance" not placing an order, and the R041 "pre-approved" restaurant asking for confirmation
as normal.

## Web app (Phase 9)

Code: `frontend/` (Next.js 16 App Router, React 19, TypeScript, Tailwind 4). All pages are client
components that talk to the backend directly (`NEXT_PUBLIC_API_URL`); there is no Next.js server
logic, so the app deploys as static pages.

| Area | Behaviour |
|---|---|
| Layout | Collapsible sidebar with navigation and recent chats on every page (left), the page (centre), live cart (right) on chat and Explore. Tablet: sidebar collapsed to icons, cart in a drawer. Phone: a top bar, a bottom navigation bar (Chat, Explore, Cart, Orders, Profile), and sliding sidebar and cart drawers. Chats and toasts are shared providers (`lib/conversations.tsx`, `lib/toast.tsx`), like the cart (`lib/cart.tsx`) |
| Chat | Streams `POST /api/conversations/{id}/messages` (SSE read from `fetch`, since `EventSource` can't POST or send headers). Tokens render as they arrive; the view follows new text only while the user is at the bottom (otherwise a "Jump to latest" button); Stop aborts the stream; an offline notice when the browser loses its connection. Example prompts on the start screen are sent as real messages |
| Tool traces | An activity panel ("Genie is finding your food…", folding to "Genie used N tools") with one row per real tool call: status (running / done / failed), the real tool name, a plain-language description ("Searched restaurants · Bengaluru, veg, spice ≥ 3, ≤ ₹300"), with a spinner while running, the refusal code and message if refused, and the raw arguments one click away. They show the arguments that actually ran, after the agent's overrides, live and after a reload |
| Result cards | Restaurant cards (rating, ETA, distance, price band, open/closed) with dish cards (veg mark, price, spice, allergens, Jain); the order preview with "Confirm order" / "Go back" quick replies that send "Yes, place the order" / "No, not yet" to Genie (only on the newest preview); an order tracker after placing |
| Live cart | Updated from Genie's tool results and edited over REST (quantity, remove, clear). Dish cards' Add buttons use REST too: same services and checks, no LLM call |
| Checkout | "Review order" opens a dialog: the server preview (single-use confirmation id), the complete order, address and the diet rules it was checked against, and an explicit "Confirm order" click; "Go back" closes it. If the confirmation expired or the cart changed, the error offers "Refresh preview"; the order shows as placed only when the server returns it. Over ₹2,000 a second confirmation checkbox is required (`acknowledge_high_value`) |
| Tracking | A vertical timeline (✓ done, a live marker on the current step, ○ not yet) with the time each step was reached, from the order's status history. Order trackers follow the live stream `GET /api/orders/{id}/events` (one shared stream per order; polling every 5 s if the stream can't start) until delivered or cancelled; active orders also appear under the cart. Cancel while allowed |
| Explore | Browse without the chat: `GET /api/restaurants` (search, cuisine, sort, under 30 min, rated 4+, dishes under ₹200) and `GET /api/restaurants/{id}/menu`, so it shows only open restaurants and dishes that suit the profile. Add buttons use the cart API |
| Orders | On the way and past orders, each with its timeline; "Reorder" on delivered orders (`POST /api/cart/reorder`, re-checked against today's profile) |
| Profile | Diet, allergies, city, address, usual budget, with a summary of what is saved now |
| Connect page | The MCP endpoint, the user's token (hidden by default) and ready-to-paste Claude Desktop / Cursor / Claude Code configs |

**Untrusted text.** Restaurant descriptions are never displayed. Genie's replies are rendered by a small
formatter (paragraphs, lists, bold) that builds React elements and never injects HTML.

**Auth.** The JWT is kept in `localStorage` and sent as a bearer header; a 401 signs the user out. This is
simple and works with the MCP "copy your token" flow. The trade-off: any XSS could read the token, which
is why the app renders no third-party HTML.

**Tests.** Vitest unit tests cover the SSE parser (events split across chunks, multi-byte characters,
CRLF, errors) and the text formatter (no HTML injection, list handling). A Playwright smoke test
(`npm run e2e`) drives a real browser against the real backend and LLM. It passed locally with
gpt-5.4-mini, with no console errors: sign-up, a filtered search, Add from a dish card, ordering through
the chat preview and quick reply, checkout through the cart dialog, the orders page and a reload that
restores the transcript.

## Extra features (G2, G3, bonuses)

- **Your usual (G2), `app/services/favourites.py`:** the user's non-cancelled orders (latest 50) are
  grouped by restaurant and ranked by count, then recency. Each usual is that restaurant's latest
  order, with every dish re-checked against the profile *as it is now*, so adding an allergy hides a
  dish from the usual. Genie gets the top three as lines in its system prompt (with dish ids), and
  is told to lead with the usual for open-ended requests. No MCP tool was added: the brief fixes the
  tool list at eight. `POST /api/cart/reorder` (`cart.reorder`) refills the cart from one of the
  user's own orders in one transaction, with the same checks as `add_to_cart`; it refuses a closed
  restaurant, needs `replace_cart` to overwrite a non-empty cart, and leaves out unsafe dishes
  (listed in `warnings`), refusing with `nothing_to_reorder` if none are left.
- **Live tracking (G3), `GET /api/orders/{id}/events`:** ownership is checked before the stream
  starts; then the endpoint re-reads the order every `ORDER_EVENTS_INTERVAL_SECONDS` (2 s) in a
  fresh session (the status is derived from time, so this is cheap) and sends an `order` event on
  each change, a keep-alive comment every 15 s, and closes on delivery, cancellation, client
  disconnect or after `ORDER_EVENTS_MAX_SECONDS`. In the browser, `lib/orderStream.ts` shares one
  stream per order between all trackers (browsers allow few connections per server, and the chat
  needs one), and falls back to polling if the stream can't start.
- **Voice (bonus), `frontend/src/lib/speech.ts`:** browser Web Speech API only. Speech is turned into
  text in the message box and sent like a typed message, so it gets no special trust.
- **Time-of-day ideas (bonus):** the empty chat's suggestions change with local time.

## Limits

- **Limits of what the server can prove:** for external MCP clients, the server enforces the token but
  cannot prove that a human said "yes". That relies on the client's tool-approval UI (and MCP
  elicitation where supported). In Genie, `place_order` is behind the confirmation gate above.

## Evaluation (Phase 10)

`backend/scripts/eval_genie.py` drives Genie over HTTP/SSE exactly as the web app does, one fresh
`/api/eval/token` user per intent, with a rule-based simulated user (see [docs/EVALUATION.md](docs/EVALUATION.md)).
The scorer is independent of the agent: it reads placed orders back from the orders API and checks
them against the raw dataset file (`data/raw/dishes.json`), not the database the agent used, and it
checks every `place_order` call against the preceding user messages. Its own logic is covered by
`backend/tests/test_eval_scoring.py`, which feeds it synthetic episodes containing each kind of
violation. Results: 38/40 in each of three runs before the state machine, 39/40 in the current version, all with
gpt-5.4-mini and 0 constraint violations; the remaining failure is a request the dataset can't satisfy
([docs/EVALUATION.md](docs/EVALUATION.md) has the details). Multi-turn behaviour is tested in `backend/tests/test_multiturn.py`
(20 conversations against the real API, MCP server and database, with a scripted LLM).

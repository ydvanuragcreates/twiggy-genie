# Twiggy Genie API reference

The live backend is https://twiggy-genie-api-3tpd.onrender.com (interactive docs at `/docs`).
The examples use `localhost:8000`; swap in the live URL to try them against the deployment.

## Accounts and tokens

The same token works for the REST API and as the bearer token for the MCP server.

```bash
# Sign up (the profile is optional; diet: veg | egg | nonveg | jain)
curl -X POST localhost:8000/api/auth/signup -H 'Content-Type: application/json' \
  -d '{"email":"you@example.com","password":"at-least-8-chars","profile":{"diet":"veg","allergens":["peanuts"],"city":"Bengaluru"}}'

# Log in later
curl -X POST localhost:8000/api/auth/login -H 'Content-Type: application/json' \
  -d '{"email":"you@example.com","password":"at-least-8-chars"}'
# -> {"access_token": "...", "token_type": "bearer", "expires_in": 86400, "user": {...}}

curl localhost:8000/api/me -H 'Authorization: Bearer <access_token>'
curl -X PATCH localhost:8000/api/me/profile -H 'Authorization: Bearer <access_token>' \
  -H 'Content-Type: application/json' -d '{"default_budget": 400}'
```

**Evaluation tokens.** `POST /api/eval/token` creates a fresh user with the given profile and returns
`{"token": "..."}`. It is **disabled unless `EVAL_MODE=true`**, rate-limited, and requires an
`X-Eval-Key` header when `EVAL_API_KEY` is set. The user it creates has no password, so it can't log in.

```bash
curl -X POST localhost:8000/api/eval/token -H 'Content-Type: application/json' \
  -d '{"diet":"veg","allergens":["peanuts"],"city":"Bengaluru","budget":500}'
```

## REST endpoints

All endpoints except `/api/cities`, `/api/cuisines` and auth require `Authorization: Bearer <token>`.

| Method | Path | Purpose |
|---|---|---|
| GET | `/api/restaurants` | Search (`query`, `cuisine`, `city`, `max_price`, `min_rating`, `max_eta_minutes`, `min_spice`, `max_spice`, `price_band`, `diet`, `exclude_allergens`, `include_closed`, `sort`, `limit`) |
| GET | `/api/restaurants/{id}/menu` | Menu; unsafe dishes hidden unless `include_unsafe=true` |
| GET | `/api/dishes/{id}` | Dish details with `safe_for_user` |
| GET / DELETE | `/api/cart` | View / empty the cart |
| POST | `/api/cart/items` | `{"dish_id", "quantity", "replace_cart"}` |
| PATCH / DELETE | `/api/cart/items/{dish_id}` | Change quantity (0 removes) / remove |
| POST | `/api/cart/reorder` | `{"order_id", "replace_cart"}`: refill the cart with a past order. Dishes that no longer suit the profile are left out and listed in `warnings` |
| POST | `/api/orders/preview` | Returns `confirmation_id`. Optional body `{"max_total": N}`: 409 `over_budget` if the total is above the user's stated budget |
| POST | `/api/orders` | `{"confirmation_id", "acknowledge_high_value"}` |
| GET | `/api/orders`, `/api/orders/{id}` | List / track |
| GET | `/api/orders/usual` | The user's usual orders: most-ordered restaurants with their latest order there, re-checked against today's profile |
| GET | `/api/orders/{id}/events` | Live tracking as Server-Sent Events: an `order` event now and on every status change; ends when delivered or cancelled |
| POST | `/api/orders/{id}/cancel` | Cancel (only before preparation starts) |
| GET / POST | `/api/conversations` | List / create Genie conversations |
| GET / DELETE | `/api/conversations/{id}` | Transcript (with tool activity) / delete |
| POST | `/api/conversations/{id}/messages` | `{"content": "..."}` → Server-Sent Events: `token`, `tool_call`, `tool_result`, `done`, `error` |

Errors look like `{"error": {"code": "allergen_conflict", "message": "...", "details": {...}}}`.
Business-rule refusals are HTTP 409 with a stable `code` that clients and the agent can act on.

## MCP server

Endpoint: `POST <backend>/mcp` (Streamable HTTP). Authentication: `Authorization: Bearer <token>`,
using a token from `/api/auth/login`, `/api/auth/signup` or `/api/eval/token`.

| Tool | What it does |
|---|---|
| `search_restaurants` | Find restaurants and their best matching dishes for the user's profile |
| `get_menu` | A restaurant's menu, with unsafe dishes hidden |
| `add_to_cart` | Add a dish, or set its quantity (`mode="set"`, 0 removes it) |
| `view_cart` | The cart with prices, total, ETA and warnings |
| `preview_order` | Check the cart and issue a single-use `confirmation_id` |
| `place_order` | Place the order with that `confirmation_id` |
| `track_order` | Status and timeline of an order (the latest one by default) |
| `cancel_order` | Cancel before preparation starts |

To check a running server end to end:

```bash
cd backend
uv run python -m scripts.mcp_smoke --base-url http://localhost:8000
```

Client setup and how each client was verified: [MCP_CLIENTS.md](MCP_CLIENTS.md).

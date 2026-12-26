# Connecting MCP clients to Twiggy Genie

The Twiggy MCP server is a **remote** server:

- **Endpoint:** `https://twiggy-genie-api-3tpd.onrender.com/mcp` (the live deployment; locally `http://localhost:8000/mcp`)
- **Transport:** Streamable HTTP
- **Auth:** `Authorization: Bearer <token>` header on every request

Each token belongs to one user. Every tool acts only on that user's profile, cart and orders.

## 1. Get a token

**Normal account.** Sign up once, then log in whenever the token expires (24 h):

```bash
curl -X POST https://twiggy-genie-api-3tpd.onrender.com/api/auth/signup -H 'Content-Type: application/json' \
  -d '{"email":"you@example.com","password":"at-least-8-chars",
       "profile":{"diet":"veg","allergens":["peanuts"],"city":"Bengaluru","default_budget":500}}'

curl -X POST https://twiggy-genie-api-3tpd.onrender.com/api/auth/login -H 'Content-Type: application/json' \
  -d '{"email":"you@example.com","password":"at-least-8-chars"}'
# -> {"access_token": "<token>", "expires_in": 86400, ...}
```

**Evaluation user.** Creates a fresh user with the given profile; the token lasts 6 h:

```bash
curl -X POST https://twiggy-genie-api-3tpd.onrender.com/api/eval/token -H 'Content-Type: application/json' \
  -d '{"diet":"veg","allergens":["peanuts"],"city":"Bengaluru","budget":500}'
# -> {"token": "<token>"}
```

Diet and allergens come from the profile and are enforced on every tool call. To change them, use
`PATCH /api/me/profile` with the same token.

## 2. Configure a client

Replace `<token>` below. Locally, use `http://localhost:8000/mcp` instead of the live URL.

### MCP Inspector

```bash
# Scriptable CLI
npx -y @modelcontextprotocol/inspector --cli https://twiggy-genie-api-3tpd.onrender.com/mcp --transport http \
  --header "Authorization: Bearer <token>" --method tools/list

npx -y @modelcontextprotocol/inspector --cli https://twiggy-genie-api-3tpd.onrender.com/mcp --transport http \
  --header "Authorization: Bearer <token>" \
  --method tools/call --tool-name search_restaurants --tool-arg min_spice=3 max_price=300

# Web UI
npx -y @modelcontextprotocol/inspector
```

In the web UI:
1. Set **Transport Type** to *Streamable HTTP* and **URL** to `https://twiggy-genie-api-3tpd.onrender.com/mcp`.
2. Under authentication or custom headers, add `Authorization: Bearer <token>`.
3. Click **Connect**.

### Claude Desktop

Claude Desktop launches MCP servers as local commands. It reaches a remote server with a static
token through the [`mcp-remote`](https://www.npmjs.com/package/mcp-remote) bridge, which needs Node.js 18+.
Open *Settings → Developer → Edit Config* (`claude_desktop_config.json`) and add:

```json
{
  "mcpServers": {
    "twiggy": {
      "command": "npx",
      "args": [
        "-y", "mcp-remote", "https://twiggy-genie-api-3tpd.onrender.com/mcp",
        "--transport", "http-only",
        "--header", "Authorization:${TWIGGY_AUTH}"
      ],
      "env": { "TWIGGY_AUTH": "Bearer <token>" }
    }
  }
}
```

Restart Claude Desktop. The 8 Twiggy tools then appear in the tools menu.

The header is passed through an environment variable because Claude Desktop on Windows mangles
arguments that contain spaces (`Bearer <token>`). For a local `http://` URL other than localhost,
also add `"--allow-http"` to `args`.

### Cursor

Cursor supports remote servers with headers natively. In `~/.cursor/mcp.json` (global) or
`.cursor/mcp.json` (project; don't commit a token):

```json
{
  "mcpServers": {
    "twiggy": {
      "url": "https://twiggy-genie-api-3tpd.onrender.com/mcp",
      "headers": { "Authorization": "Bearer <token>" }
    }
  }
}
```

### Claude Code

```bash
claude mcp add --transport http twiggy https://twiggy-genie-api-3tpd.onrender.com/mcp \
  --header "Authorization: Bearer <token>"
```

### Any other client

Any client that speaks Streamable HTTP and can send a custom header works. The server supports both
the classic `initialize` handshake and the 2026-07-28 discovery flow.

## 3. Try it

Ask the assistant something like:

> Find something spicy under ₹300 that arrives in 30 minutes, add it to my cart and show me the order preview.

The assistant should call `search_restaurants` → `add_to_cart` → `preview_order`, then **stop and ask
you to confirm**. The server only accepts `place_order` with the `confirmation_id` from that preview.

## 4. Smoke test

From `backend/`, this runs the full flow (auth required, 8 tools, refusals, order → track → cancel)
with the official MCP client over HTTP:

```bash
uv run python -m scripts.mcp_smoke --base-url https://twiggy-genie-api-3tpd.onrender.com            # mints an eval token
uv run python -m scripts.mcp_smoke --base-url https://twiggy-genie-api-3tpd.onrender.com --token <token>
```

### What a client can rely on

- **8 tools**, each with a JSON Schema for input (types, bounds, patterns, enums, required fields)
  and for output. Results come as `structuredContent` that validates against the output schema, plus
  the same JSON as a text block for clients that only read text.
- **Refusals** are tool errors (`isError: true`) whose text is `{"error": {"code", "message", "details"}}`.
  Codes are stable (e.g. `diet_conflict`, `allergen_conflict`, `over_budget`, `restaurant_closed`,
  `invalid_confirmation`, `confirmation_expired`, `confirmation_used`, `confirmation_invalidated`,
  `high_value_ack_required`, `order_not_found`). Schema violations are rejected before any tool runs.
- **Annotations**: `search_restaurants`, `get_menu`, `view_cart` and `track_order` are read-only;
  `place_order` and `cancel_order` are destructive, so clients that ask before destructive calls will ask.
- **Confirmation protocol**: `preview_order` returns `confirmation_id` (`cnf_` + 128 random bits)
  and `expires_at` (10 minutes). The server stores only its SHA-256 hash. The id is bound to the user,
  their cart, the cart version, and a hash of the items, prices and delivery address. It works once.
  Any cart change (from any client or the web app), a newer preview, or a change to prices or the delivery
  address voids it.

## Troubleshooting

| Symptom | Cause / fix |
|---|---|
| HTTP 401, or the client starts an OAuth sign-in | Missing, invalid or expired token. Get a new one (step 1). The server does not offer OAuth, so the client's OAuth attempt will fail |
| HTTP 421 "Invalid Host header" | The backend's hostname is missing from `MCP_ALLOWED_HOSTS` (DNS-rebinding protection). Add it, e.g. `api.example.com` |
| HTTP 403 "Invalid Origin header" | A browser-based client's origin is missing from `MCP_ALLOWED_ORIGINS` |
| Tool result has `isError: true` with `{"error": {"code": ...}}` | A business rule refused the action (e.g. `allergen_conflict`, `restaurant_closed`, `confirmation_invalidated`). The message says what to do |

## Verification record

Run on 2026-12-21 against a local server (`uvicorn`, PostgreSQL 16, full dataset), using an
eval-token user (veg, peanut allergy, Bengaluru, budget ₹500).

| Client | What was run | Result |
|---|---|---|
| **MCP Inspector 2.13.0 (CLI)**, Streamable HTTP | `tools/list`; search (spicy ≤ ₹300 ≤ 30 min); add D2114; add D0002; set quantity 2; place with an invented id; preview; place; place again; track; cancel; add a dish from closed R013; jain + extra allergens; `diet=keto`; no token; forged `alg:none` token | 8 tools with input and output schemas. 8 matches; budget warning at ₹544. Refusals: `diet_conflict`, `invalid_confirmation`, `confirmation_used`, `restaurant_closed`. Diet tightened to jain and allergens combined; `keto` rejected with the allowed values. No or forged token → 401, after which Inspector tries an OAuth sign-in (non-interactive) and stops |
| **mcp-remote 0.19.0** stdio bridge (the Claude Desktop path), driven over stdio by the MCP Python client | The exact `npx -y mcp-remote … --transport http-only --header "Authorization:${AUTH_HEADER}"` command from the config above | Handshake protocol 2025-11-25. 8 tools listed, structured search results passed through, `diet_conflict` refusal passed through |
| **MCP Python SDK 2.4 client**, real HTTP (`scripts/mcp_smoke.py`) | Full smoke test in `legacy` and `auto` modes | All checks passed in both modes |
| Automated tests (`tests/test_mcp.py`) | 17 tests over in-process Streamable HTTP | All pass |

Re-checked on 2026-12-22, after the guardrail hardening:

| Client | What was run | Result |
|---|---|---|
| **MCP Inspector 2.20.0 (CLI)** against the local server, eval-token user | `tools/list`; `add_to_cart D0001`; `preview_order`; `place_order` with an invented id; `place_order` with the preview's id; the same again; `track_order`; `cancel_order`; a garbage token | 8 tools. Cart total ₹343. Refusals: `invalid_confirmation`, then `confirmation_used` on reuse. The real id placed the order (`PLACED`), tracking showed it, and cancelling gave `CANCELLED`. The garbage token got HTTP 401; Inspector then wanted an interactive OAuth sign-in, as before |
| **`tests/test_mcp_integration.py`** (27 tests, official SDK client) | The 10 rubric properties (table in the file's docstring). 4 of the tests start a real `uvicorn` process on a TCP port and connect over the network, the way a remote client does | All pass. Five clients racing to use one confirmation id produced exactly one order |

**Not yet verified:**
- The Inspector **web UI** steps (only the CLI was run).
- The Claude Desktop and Cursor applications themselves were not run. The Claude Desktop configuration uses the
  same `mcp-remote` command verified above. The Cursor configuration uses the same Streamable HTTP + header path
  that Inspector and the SDK client verified.
- Testing against the deployed HTTPS endpoint happens in Phase 11.

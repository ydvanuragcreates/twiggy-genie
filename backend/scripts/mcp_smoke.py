"""End-to-end smoke test of a running Twiggy MCP server, using the official MCP client
over real HTTP. Use it against localhost or a deployment.

    # mint a fresh eval user (server needs EVAL_MODE=true) and run all checks
    uv run python -m scripts.mcp_smoke --base-url http://localhost:8000

    # or bring your own token
    uv run python -m scripts.mcp_smoke --base-url https://api.example.com --token <JWT>

Checks: auth is required; exactly the 8 tools; a dietary conflict is refused; an
invented confirmation id is refused; search -> add -> preview -> place -> track -> cancel
works. It places one order and cancels it right away. Exits non-zero on any failure.
"""

import argparse
import asyncio
import json
import sys

import httpx
import httpx2
from mcp import Client
from mcp.client.streamable_http import streamable_http_client

EXPECTED_TOOLS = {
    "search_restaurants", "get_menu", "add_to_cart", "view_cart",
    "preview_order", "place_order", "track_order", "cancel_order",
}  # fmt: skip


def error_code(result) -> str | None:
    if not result.is_error:
        return None
    text = result.content[0].text
    try:
        return json.loads(text[text.index("{") :])["error"]["code"]
    except (ValueError, KeyError):
        return text[:80]


class Checks:
    def __init__(self) -> None:
        self.failed = 0

    def check(self, name: str, passed: bool, detail: str = "") -> None:
        self.failed += not passed
        print(f"  [{'PASS' if passed else 'FAIL'}] {name}{f' - {detail}' if detail else ''}")


async def run(base_url: str, token: str | None, mode: str) -> int:
    base_url = base_url.rstrip("/")
    mcp_url = f"{base_url}/mcp"
    c = Checks()

    if token is None:
        r = httpx.post(
            f"{base_url}/api/eval/token",
            json={"diet": "veg", "allergens": ["peanuts"], "city": "Bengaluru", "budget": 500},
            timeout=30,
        )
        c.check("POST /api/eval/token", r.status_code == 200, f"HTTP {r.status_code}")
        if r.status_code != 200:
            return 1
        token = r.json()["token"]

    r = httpx.post(
        mcp_url,
        json={"jsonrpc": "2.0", "id": 1, "method": "tools/list"},
        headers={"Accept": "application/json, text/event-stream"},
        timeout=30,
    )
    c.check("/mcp rejects requests without a token", r.status_code == 401, f"HTTP {r.status_code}")

    async with httpx2.AsyncClient(headers={"Authorization": f"Bearer {token}"}, timeout=60) as http:
        async with Client(streamable_http_client(mcp_url, http_client=http), mode=mode) as client:
            names = {t.name for t in (await client.list_tools()).tools}
            c.check("exactly the 8 required tools", names == EXPECTED_TOOLS, ", ".join(sorted(names)))

            res = await client.call_tool("search_restaurants", {"limit": 5, "sort": "eta"})
            s = res.structured_content or {}
            c.check("search_restaurants", not res.is_error and s.get("total_matches", 0) > 0,
                    f"{s.get('total_matches')} matches, constraints={s.get('constraints')}")  # fmt: skip
            if res.is_error or not s.get("restaurants"):
                return 1
            diet = (s["constraints"] or {}).get("diet")
            dish = s["restaurants"][0]["top_dishes"][0]

            menu = await client.call_tool("get_menu", {"restaurant_id": "R001"})
            c.check("get_menu R001", not menu.is_error, f"{len((menu.structured_content or {}).get('dishes', []))} dishes shown")

            if diet in ("veg", "jain"):
                code = error_code(await client.call_tool("add_to_cart", {"dish_id": "D0002"}))  # Chettinad Chicken
                c.check("non-veg dish refused for a veg user", code == "diet_conflict", str(code))

            code = error_code(await client.call_tool("place_order", {"confirmation_id": "cnf_made_up_by_the_model"}))
            c.check("invented confirmation id refused", code == "invalid_confirmation", str(code))

            await client.call_tool("add_to_cart", {"dish_id": dish["id"], "quantity": 0, "mode": "set"})  # reset if present
            res = await client.call_tool("add_to_cart", {"dish_id": dish["id"], "replace_cart": True})
            c.check("add_to_cart", not res.is_error, f"{dish['id']} {dish['name']} Rs {dish['price']}")
            cart = (await client.call_tool("view_cart", {})).structured_content
            c.check("view_cart", cart["pricing"]["total"] == dish["price"] * cart["items"][0]["quantity"])

            preview = await client.call_tool("preview_order", {})
            p = preview.structured_content or {}
            c.check("preview_order issues a confirmation id", str(p.get("confirmation_id", "")).startswith("cnf_"))
            if preview.is_error:
                return 1

            placed = await client.call_tool(
                "place_order",
                {"confirmation_id": p["confirmation_id"], "acknowledge_high_value": p["requires_high_value_ack"]},
            )
            o = placed.structured_content or {}
            c.check("place_order with the preview's id", not placed.is_error and o.get("status") == "PLACED")
            if placed.is_error:
                return 1
            reuse = error_code(await client.call_tool("place_order", {"confirmation_id": p["confirmation_id"]}))
            c.check("confirmation id is single-use", reuse == "confirmation_used", str(reuse))

            tracked = (await client.call_tool("track_order", {"order_id": o["id"]})).structured_content
            c.check("track_order", tracked["id"] == o["id"], tracked["status"])
            cancelled = await client.call_tool("cancel_order", {"order_id": o["id"]})
            c.check("cancel_order", (cancelled.structured_content or {}).get("status") == "CANCELLED")

    print(f"\n{'All checks passed' if not c.failed else f'{c.failed} check(s) FAILED'} against {mcp_url}")
    return 1 if c.failed else 0


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--base-url", default="http://localhost:8000", help="Backend URL (without /mcp)")
    ap.add_argument("--token", help="Bearer token; omit to mint one via /api/eval/token")
    ap.add_argument("--mode", default="legacy", choices=["legacy", "auto"], help="Protocol negotiation mode")
    args = ap.parse_args()
    sys.exit(asyncio.run(run(args.base_url, args.token, args.mode)))

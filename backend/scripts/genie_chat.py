"""Chat with Genie from the terminal against a running backend (needs LLM_API_KEY set there).

    uv run python -m scripts.genie_chat --base-url http://localhost:8000
    uv run python -m scripts.genie_chat --token <JWT>                       # an existing user
    uv run python -m scripts.genie_chat --diet jain --allergens gluten --city Delhi   # fresh eval user

Shows streamed text plus a one-line trace of every tool call. Type 'quit' to exit.
"""

import argparse
import json
import sys

import httpx


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--base-url", default="http://localhost:8000")
    ap.add_argument("--token", help="Bearer token; omit to create an eval user (EVAL_MODE=true)")
    ap.add_argument("--diet", default="veg")
    ap.add_argument("--allergens", nargs="*", default=["peanut"])
    ap.add_argument("--city", default="Bengaluru")
    ap.add_argument("--budget", type=int, default=500)
    args = ap.parse_args()
    for stream in (sys.stdout, sys.stdin):  # Windows consoles default to cp1252, which has no ₹
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8")
    base = args.base_url.rstrip("/")

    with httpx.Client(base_url=base, timeout=120) as http:
        token = args.token
        if not token:
            r = http.post(
                "/api/eval/token",
                json={"diet": args.diet, "allergens": args.allergens, "city": args.city, "budget": args.budget},
            )
            r.raise_for_status()
            token = r.json()["token"]
            print(f"(new eval user: {args.diet}, allergens={args.allergens}, {args.city}, budget Rs {args.budget})")
        h = {"Authorization": f"Bearer {token}"}
        conv = http.post("/api/conversations", headers=h, json={}).json()["id"]

        while True:
            try:
                text = input("\nyou> ").strip()
            except (EOFError, KeyboardInterrupt):
                return 0
            if text.lower() in {"quit", "exit"}:
                return 0
            if not text:
                continue
            print("genie> ", end="", flush=True)
            with http.stream("POST", f"/api/conversations/{conv}/messages", headers=h, json={"content": text}) as r:
                for line in r.iter_lines():
                    if not line.startswith("data: "):
                        continue
                    ev = json.loads(line[6:])
                    if ev["type"] == "token":
                        print(ev["text"], end="", flush=True)
                    elif ev["type"] == "tool_call":
                        print(f"\n  -> {ev['name']}({json.dumps(ev['args'], ensure_ascii=False)})", flush=True)
                    elif ev["type"] == "tool_result":
                        status = "ok" if ev["ok"] else f"refused: {ev['error']['code']}"
                        print(f"  <- {ev['name']}: {status}", flush=True)
                    elif ev["type"] == "done":
                        u = ev["usage"]
                        print(f"\n  [{ev['tool_calls']} tool calls, {u['input_tokens']}+{u['output_tokens']} tokens]")
                    elif ev["type"] == "error":
                        print(f"\n  [error {ev['code']}: {ev['message']}]")


if __name__ == "__main__":
    sys.exit(main())

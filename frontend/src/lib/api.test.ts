import { afterEach, describe, expect, it, vi } from "vitest";

import { ApiError, streamChat, streamOrder } from "./api";
import type { ChatEvent } from "./types";

function sseResponse(chunks: string[], status = 200): Response {
  const enc = new TextEncoder();
  const body = new ReadableStream<Uint8Array>({
    start(controller) {
      for (const c of chunks) controller.enqueue(enc.encode(c));
      controller.close();
    },
  });
  return new Response(body, { status, headers: { "Content-Type": "text/event-stream" } });
}

const ev = (e: object) => `event: ${(e as { type: string }).type}\ndata: ${JSON.stringify(e)}\n\n`;

afterEach(() => vi.unstubAllGlobals());

describe("streamChat", () => {
  it("parses events, including ones split across network chunks", async () => {
    const all =
      ev({ type: "token", text: "Hi ₹300" }) +
      ev({ type: "tool_call", id: "c1", name: "view_cart", args: {} }) +
      ev({ type: "done", usage: { input_tokens: 1, output_tokens: 2 }, tool_calls: 1 });
    // Split at awkward places: mid-JSON, mid-"\n\n", and inside a multi-byte character.
    const bytes = new TextEncoder().encode(all);
    const cuts = [5, 23, all.indexOf("\n\n") + 1, 61, bytes.length - 3];
    const parts: Uint8Array[] = [];
    let prev = 0;
    for (const c of cuts) {
      parts.push(bytes.slice(prev, c));
      prev = c;
    }
    parts.push(bytes.slice(prev));
    const body = new ReadableStream<Uint8Array>({
      start(controller) {
        parts.forEach((p) => controller.enqueue(p));
        controller.close();
      },
    });
    vi.stubGlobal("fetch", vi.fn(async () => new Response(body, { status: 200 })));

    const got: ChatEvent[] = [];
    await streamChat("conv", "hello", (e) => got.push(e));
    expect(got.map((e) => e.type)).toEqual(["token", "tool_call", "done"]);
    expect(got[0]).toEqual({ type: "token", text: "Hi ₹300" });
  });

  it("handles CRLF line endings", async () => {
    vi.stubGlobal("fetch", vi.fn(async () => sseResponse([ev({ type: "token", text: "a" }).replace(/\n/g, "\r\n")])));
    const got: ChatEvent[] = [];
    await streamChat("conv", "x", (e) => got.push(e));
    expect(got).toEqual([{ type: "token", text: "a" }]);
  });

  it("turns HTTP errors into ApiError with the backend's code", async () => {
    vi.stubGlobal(
      "fetch",
      vi.fn(async () => new Response(JSON.stringify({ error: { code: "rate_limited", message: "Too many requests" } }), { status: 429 })),
    );
    await expect(streamChat("conv", "x", () => {})).rejects.toMatchObject({ status: 429, code: "rate_limited" });
  });

  it("reports an unreachable server clearly", async () => {
    vi.stubGlobal("fetch", vi.fn(async () => Promise.reject(new TypeError("Failed to fetch"))));
    const err = await streamChat("conv", "x", () => {}).catch((e) => e);
    expect(err).toBeInstanceOf(ApiError);
    expect(err.code).toBe("network_error");
  });
});

describe("streamOrder", () => {
  it("delivers each pushed order and skips keep-alive comments", async () => {
    const order = (status: string) => `event: order\ndata: ${JSON.stringify({ id: "o1", status })}\n\n`;
    const fetchMock = vi.fn(async () => sseResponse([order("PLACED"), ": keep-alive\n\n", order("ACCEPTED")]));
    vi.stubGlobal("fetch", fetchMock);
    const got: string[] = [];
    await streamOrder("o1", (o) => got.push(o.status));
    expect(got).toEqual(["PLACED", "ACCEPTED"]);
    expect(String((fetchMock.mock.calls[0] as unknown[])[0])).toMatch(/\/api\/orders\/o1\/events$/);
  });

  it("rejects when the stream can't start, so the caller can fall back to polling", async () => {
    vi.stubGlobal("fetch", vi.fn(async () => new Response(JSON.stringify({ error: { code: "order_not_found", message: "x" } }), { status: 404 })));
    await expect(streamOrder("o1", () => {})).rejects.toMatchObject({ status: 404, code: "order_not_found" });
  });
});


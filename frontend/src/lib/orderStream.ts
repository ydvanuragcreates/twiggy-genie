// Live order updates, shared: however many trackers show an order (chat, cart panel, orders
// page), the browser keeps one stream per order. Browsers allow only a few connections per
// server, so one stream per tracker could starve the chat.

import { api, streamOrder } from "./api";
import type { Order } from "./types";

type Listener = (order: Order) => void;

interface Feed {
  listeners: Set<Listener>;
  controller: AbortController;
  poll?: ReturnType<typeof setInterval>;
}

const feeds = new Map<string, Feed>();
const POLL_MS = 5000;
const TERMINAL = new Set(["DELIVERED", "CANCELLED"]);

function start(orderId: string): Feed {
  const feed: Feed = { listeners: new Set(), controller: new AbortController() };
  const emit = (o: Order) => feed.listeners.forEach((l) => l(o));
  streamOrder(orderId, emit, feed.controller.signal).catch(() => {
    // No live stream (old server, proxy, network): fall back to asking every few seconds.
    if (feed.controller.signal.aborted) return;
    feed.poll = setInterval(() => {
      api
        .order(orderId)
        .then((o) => {
          emit(o);
          if (TERMINAL.has(o.status)) clearInterval(feed.poll);
        })
        .catch(() => {});
    }, POLL_MS);
  });
  return feed;
}

/** Follow an order's status. Returns the function that stops following. */
export function subscribeOrder(orderId: string, listener: Listener): () => void {
  let feed = feeds.get(orderId);
  if (!feed) {
    feed = start(orderId);
    feeds.set(orderId, feed);
  }
  feed.listeners.add(listener);
  return () => {
    const f = feeds.get(orderId);
    if (!f) return;
    f.listeners.delete(listener);
    if (f.listeners.size === 0) {
      f.controller.abort();
      if (f.poll) clearInterval(f.poll);
      feeds.delete(orderId);
    }
  };
}

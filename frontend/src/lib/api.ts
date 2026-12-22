// Thin client for the Twiggy backend. The token is the user's JWT; the backend derives the
// user from it, so nothing here ever sends a user id.

import type {
  Cart,
  ChatEvent,
  Conversation,
  ConversationDetail,
  MenuResult,
  Order,
  OrderPreview,
  Profile,
  SearchResult,
  TokenResponse,
  User,
  UsualOrder,
} from "./types";

export const API_URL = (process.env.NEXT_PUBLIC_API_URL || "http://localhost:8000").replace(/\/$/, "");
const TOKEN_KEY = "twiggy.token";

export class ApiError extends Error {
  constructor(
    public status: number,
    public code: string,
    message: string,
    public details: Record<string, unknown> = {},
  ) {
    super(message);
  }
}

export function getToken(): string | null {
  return typeof window === "undefined" ? null : window.localStorage.getItem(TOKEN_KEY);
}

export function setToken(token: string | null) {
  if (token) window.localStorage.setItem(TOKEN_KEY, token);
  else window.localStorage.removeItem(TOKEN_KEY);
}

// Called when the backend rejects the token (expired / revoked): the auth provider signs out.
let onUnauthorized: (() => void) | null = null;
export function setUnauthorizedHandler(fn: (() => void) | null) {
  onUnauthorized = fn;
}

async function toError(res: Response): Promise<ApiError> {
  let body: { error?: { code?: string; message?: string; details?: Record<string, unknown> } } = {};
  try {
    body = await res.json();
  } catch {
    /* not JSON */
  }
  const err = body.error ?? {};
  return new ApiError(res.status, err.code ?? `http_${res.status}`, err.message ?? res.statusText, err.details ?? {});
}

async function request<T>(method: string, path: string, body?: unknown): Promise<T> {
  const headers: Record<string, string> = {};
  const token = getToken();
  if (token) headers.Authorization = `Bearer ${token}`;
  if (body !== undefined) headers["Content-Type"] = "application/json";
  let res: Response;
  try {
    res = await fetch(`${API_URL}${path}`, {
      method,
      headers,
      body: body === undefined ? undefined : JSON.stringify(body),
    });
  } catch {
    throw new ApiError(0, "network_error", "Can't reach the Twiggy server. Is it running?");
  }
  if (res.status === 401 && token) onUnauthorized?.();
  if (!res.ok) throw await toError(res);
  if (res.status === 204) return undefined as T;
  return (await res.json()) as T;
}

/** Filters for GET /api/restaurants (the backend's SearchFilters). */
export interface RestaurantFilters {
  query?: string;
  cuisine?: string;
  min_rating?: number;
  max_eta_minutes?: number;
  max_price?: number;
  sort?: "rating" | "eta" | "price";
  limit?: number;
}

function query(params: object): string {
  const q = new URLSearchParams();
  for (const [k, v] of Object.entries(params)) if (v !== undefined && v !== null && v !== "") q.set(k, String(v));
  const s = q.toString();
  return s ? `?${s}` : "";
}

export const api = {
  signup: (email: string, password: string, profile?: Partial<Profile>) =>
    request<TokenResponse>("POST", "/api/auth/signup", { email, password, profile }),
  login: (email: string, password: string) => request<TokenResponse>("POST", "/api/auth/login", { email, password }),
  me: () => request<User>("GET", "/api/me"),
  updateProfile: (patch: Partial<Profile>) => request<User>("PATCH", "/api/me/profile", patch),
  cities: () => request<string[]>("GET", "/api/cities"),
  cuisines: () => request<string[]>("GET", "/api/cuisines"),
  searchRestaurants: (f: RestaurantFilters = {}) => request<SearchResult>("GET", `/api/restaurants${query(f)}`),
  menu: (restaurantId: string) => request<MenuResult>("GET", `/api/restaurants/${encodeURIComponent(restaurantId)}/menu`),

  cart: () => request<Cart>("GET", "/api/cart"),
  addToCart: (dish_id: string, quantity = 1, replace_cart = false) =>
    request<Cart>("POST", "/api/cart/items", { dish_id, quantity, replace_cart }),
  setQuantity: (dish_id: string, quantity: number) =>
    request<Cart>("PATCH", `/api/cart/items/${encodeURIComponent(dish_id)}`, { quantity }),
  removeItem: (dish_id: string) => request<Cart>("DELETE", `/api/cart/items/${encodeURIComponent(dish_id)}`),
  clearCart: () => request<Cart>("DELETE", "/api/cart"),
  reorder: (order_id: string, replace_cart = false) => request<Cart>("POST", "/api/cart/reorder", { order_id, replace_cart }),

  previewOrder: () => request<OrderPreview>("POST", "/api/orders/preview"),
  placeOrder: (confirmation_id: string, acknowledge_high_value: boolean) =>
    request<Order>("POST", "/api/orders", { confirmation_id, acknowledge_high_value }),
  orders: () => request<Order[]>("GET", "/api/orders"),
  usualOrders: () => request<UsualOrder[]>("GET", "/api/orders/usual"),
  order: (id: string) => request<Order>("GET", `/api/orders/${encodeURIComponent(id)}`),
  cancelOrder: (id: string) => request<Order>("POST", `/api/orders/${encodeURIComponent(id)}/cancel`),

  conversations: () => request<Conversation[]>("GET", "/api/conversations"),
  newConversation: () => request<Conversation>("POST", "/api/conversations", {}),
  conversation: (id: string) => request<ConversationDetail>("GET", `/api/conversations/${encodeURIComponent(id)}`),
  deleteConversation: (id: string) => request<void>("DELETE", `/api/conversations/${encodeURIComponent(id)}`),
};

/**
 * Send a chat message and stream Genie's reply. EventSource can't POST or send headers,
 * so this reads the SSE stream from fetch directly.
 */
export async function streamChat(
  conversationId: string,
  content: string,
  onEvent: (event: ChatEvent) => void,
  signal?: AbortSignal,
): Promise<void> {
  const token = getToken();
  let res: Response;
  try {
    res = await fetch(`${API_URL}/api/conversations/${encodeURIComponent(conversationId)}/messages`, {
      method: "POST",
      headers: { "Content-Type": "application/json", ...(token ? { Authorization: `Bearer ${token}` } : {}) },
      body: JSON.stringify({ content }),
      signal,
    });
  } catch (e) {
    if ((e as Error).name === "AbortError") return;
    throw new ApiError(0, "network_error", "Can't reach the Twiggy server. Is it running?");
  }
  if (res.status === 401 && token) onUnauthorized?.();
  if (!res.ok || !res.body) throw await toError(res);
  await readSse(res.body, (data) => onEvent(JSON.parse(data) as ChatEvent));
}

/**
 * Live tracking: the server pushes the order on every status change and closes the stream
 * once it is delivered or cancelled. Resolves when the stream ends; throws if it can't start.
 */
export async function streamOrder(orderId: string, onOrder: (order: Order) => void, signal?: AbortSignal): Promise<void> {
  const token = getToken();
  let res: Response;
  try {
    res = await fetch(`${API_URL}/api/orders/${encodeURIComponent(orderId)}/events`, {
      headers: token ? { Authorization: `Bearer ${token}` } : {},
      signal,
    });
  } catch (e) {
    if ((e as Error).name === "AbortError") return;
    throw new ApiError(0, "network_error", "Can't reach the Twiggy server. Is it running?");
  }
  if (res.status === 401 && token) onUnauthorized?.();
  if (!res.ok || !res.body) throw await toError(res);
  await readSse(res.body, (data) => onOrder(JSON.parse(data) as Order));
}

/** Read a Server-Sent Events body, calling onData with each event's data. Comments (keep-alives) are skipped. */
export async function readSse(body: ReadableStream<Uint8Array>, onData: (data: string) => void): Promise<void> {
  const reader = body.getReader();
  const decoder = new TextDecoder();
  let buffer = "";
  for (;;) {
    const { value, done } = await reader.read();
    if (done) break;
    buffer += decoder.decode(value, { stream: true }).replace(/\r\n/g, "\n");
    let end: number;
    while ((end = buffer.indexOf("\n\n")) !== -1) {
      const block = buffer.slice(0, end);
      buffer = buffer.slice(end + 2);
      const data = block
        .split("\n")
        .filter((line) => line.startsWith("data:"))
        .map((line) => line.slice(5).trimStart())
        .join("\n");
      if (data) onData(data);
    }
  }
}

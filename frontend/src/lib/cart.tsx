"use client";

import { createContext, useCallback, useContext, useEffect, useMemo, useState } from "react";

import { api, ApiError } from "./api";
import { useAuth } from "./auth";
import type { Cart, Order } from "./types";

/**
 * The live cart and the user's orders, shared by the chat (which refreshes them after
 * Genie's tool calls) and the cart panel (which edits the cart over REST).
 */
interface CartState {
  cart: Cart | null;
  orders: Order[];
  error: string | null;
  refresh: () => Promise<void>;
  refreshOrders: () => Promise<void>;
  setCart: (cart: Cart) => void;
  /** Run a cart mutation and show its refusal (allergen, closed, ...) instead of throwing. */
  mutate: (fn: () => Promise<Cart>) => Promise<boolean>;
  clearError: () => void;
}

const CartContext = createContext<CartState | null>(null);

export function CartProvider({ children }: { children: React.ReactNode }) {
  const { user } = useAuth();
  const [cart, setCart] = useState<Cart | null>(null);
  const [orders, setOrders] = useState<Order[]>([]);
  const [error, setError] = useState<string | null>(null);

  const refresh = useCallback(async () => {
    try {
      setCart(await api.cart());
    } catch {
      /* shown as stale; the next action retries */
    }
  }, []);

  const refreshOrders = useCallback(async () => {
    try {
      setOrders(await api.orders());
    } catch {
      /* ignore */
    }
  }, []);

  // Load the signed-in user's cart and orders (the fetch runs again for each new user).
  useEffect(() => {
    if (!user) return;
    api.cart().then(setCart).catch(() => {});
    api.orders().then(setOrders).catch(() => {});
  }, [user]);

  const mutate = useCallback(async (fn: () => Promise<Cart>) => {
    setError(null);
    try {
      setCart(await fn());
      return true;
    } catch (e) {
      setError(e instanceof ApiError ? e.message : "Something went wrong");
      return false;
    }
  }, []);

  // Signed out: show nothing (the previous user's data is replaced on the next sign-in's fetch).
  const value = useMemo(
    () => ({
      cart: user ? cart : null,
      orders: user ? orders : [],
      error,
      refresh,
      refreshOrders,
      setCart,
      mutate,
      clearError: () => setError(null),
    }),
    [user, cart, orders, error, refresh, refreshOrders, mutate],
  );
  return <CartContext.Provider value={value}>{children}</CartContext.Provider>;
}

export function useCart(): CartState {
  const ctx = useContext(CartContext);
  if (!ctx) throw new Error("useCart outside CartProvider");
  return ctx;
}

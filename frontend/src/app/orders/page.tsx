"use client";

import { Receipt, RotateCcw } from "lucide-react";
import Link from "next/link";
import { useEffect, useState } from "react";

import { OrderTracker } from "@/components/OrderTracker";
import { HeroBanner } from "@/components/HeroBanner";
import { Shell } from "@/components/Shell";
import { Button, Spinner } from "@/components/ui";
import { api } from "@/lib/api";
import { useCart } from "@/lib/cart";
import { time } from "@/lib/format";
import { useToast } from "@/lib/toast";
import type { Order } from "@/lib/types";

const day = (iso: string) => new Date(iso).toLocaleDateString("en-IN", { weekday: "short", day: "numeric", month: "short" });

export default function OrdersPage() {
  const { orders, cart, refreshOrders, mutate } = useCart();
  const toast = useToast();
  const [loaded, setLoaded] = useState(false);
  const [busy, setBusy] = useState<string | null>(null);

  useEffect(() => {
    refreshOrders().finally(() => setLoaded(true));
  }, [refreshOrders]);

  const active = orders.filter((o) => o.status !== "DELIVERED" && o.status !== "CANCELLED");
  const past = orders.filter((o) => o.status === "DELIVERED" || o.status === "CANCELLED");

  async function reorder(o: Order) {
    const replace = Boolean(cart?.items.length);
    if (replace && !window.confirm(`Replace your cart with this order from ${o.restaurant_name}?`)) return;
    setBusy(o.id);
    try {
      if (await mutate(() => api.reorder(o.id, replace))) toast(`Added your order from ${o.restaurant_name} to the cart`);
    } finally {
      setBusy(null);
    }
  }

  return (
    <Shell>
      <div className="min-h-0 flex-1 overflow-y-auto">
        <div className="mx-auto max-w-2xl px-4 py-8 sm:px-6">
          <HeroBanner compact title="Your orders" subtitle="Track what's on the way, or order a favourite again." />

          {!loaded && orders.length === 0 && (
            <div className="mt-6 space-y-4" aria-label="Loading orders">
              <div className="skeleton h-48 rounded-2xl" />
              <div className="skeleton h-48 rounded-2xl" />
            </div>
          )}

          {loaded && orders.length === 0 && (
            <div className="mt-6 flex flex-col items-center rounded-2xl border border-dashed border-line bg-surface px-6 py-14 text-center">
              <Receipt className="size-8 text-muted/60" aria-hidden />
              <p className="mt-3 font-semibold">No orders yet</p>
              <p className="mt-1 text-sm text-muted">When you order, you can follow it here.</p>
              <Link href="/" className="mt-4 text-sm font-semibold text-brand-600 hover:underline">
                Ask Genie for something tasty
              </Link>
            </div>
          )}

          {active.length > 0 && (
            <section className="mt-6" aria-labelledby="active-title">
              <h2 id="active-title" className="mb-3 text-sm font-semibold text-muted">
                On the way
              </h2>
              <div className="space-y-4">
                {active.map((o) => (
                  <OrderTracker key={o.id} initial={o} />
                ))}
              </div>
            </section>
          )}

          {past.length > 0 && (
            <section className="mt-8" aria-labelledby="past-title">
              <h2 id="past-title" className="mb-3 text-sm font-semibold text-muted">
                Past orders
              </h2>
              <div className="space-y-4">
                {past.map((o) => (
                  <div key={o.id}>
                    <div className="mb-1.5 flex items-center justify-between gap-2 px-1">
                      <p className="text-xs text-muted">
                        {day(o.placed_at)} at {time(o.placed_at)}
                      </p>
                      {o.status === "DELIVERED" && (
                        <Button size="sm" variant="ghost" onClick={() => reorder(o)} disabled={busy !== null}>
                          {busy === o.id ? <Spinner /> : <RotateCcw className="size-3.5" aria-hidden />} Reorder
                        </Button>
                      )}
                    </div>
                    <OrderTracker initial={o} />
                  </div>
                ))}
              </div>
            </section>
          )}
        </div>
      </div>
    </Shell>
  );
}

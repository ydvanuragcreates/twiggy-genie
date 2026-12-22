"use client";

import { RotateCcw, Sparkles } from "lucide-react";
import { useEffect, useState } from "react";

import { api } from "@/lib/api";
import { useCart } from "@/lib/cart";
import { cn, rupees } from "@/lib/format";
import type { UsualOrder } from "@/lib/types";

import { Button, FoodTile, Pill, Spinner } from "./ui";

const day = (iso: string) => new Date(iso).toLocaleDateString("en-IN", { day: "numeric", month: "short" });

/**
 * "Order again": the user's usual orders (G2). "Add to cart" refills the cart over REST (with the
 * same safety checks); "Ask Genie" hands it to the chat.
 */
export function UsualOrders({ onAsk, onDark = false }: { onAsk: (text: string) => void; onDark?: boolean }) {
  const { cart, mutate } = useCart();
  const [usuals, setUsuals] = useState<UsualOrder[] | null>(null);
  const [busy, setBusy] = useState<string | null>(null);

  useEffect(() => {
    api.usualOrders().then(setUsuals).catch(() => setUsuals([]));
  }, []);

  if (!usuals?.length) return null;

  async function reorder(u: UsualOrder) {
    const replace = Boolean(cart?.items.length);
    if (replace && !window.confirm(`Replace your cart with your usual from ${u.restaurant.name}?`)) return;
    setBusy(u.order_id);
    try {
      await mutate(() => api.reorder(u.order_id, replace)); // a refusal shows in the cart panel
    } finally {
      setBusy(null);
    }
  }

  return (
    <section className="w-full text-left" aria-labelledby="usual-title">
      <h2 id="usual-title" className={cn("mb-3 flex items-center gap-2 text-base font-bold", onDark ? "text-white" : "text-ink")}>
        <RotateCcw className={cn("size-4", onDark ? "text-brand-300" : "text-brand-500")} aria-hidden /> Order again
      </h2>
      <div className="grid gap-3 sm:grid-cols-2">
        {usuals.map((u) => {
          const available = u.items.filter((i) => i.available);
          const left = u.items.length - available.length;
          return (
            <div key={u.order_id} className="flex flex-col rounded-2xl bg-white p-3 shadow-card ring-1 ring-line">
              <div className="flex items-start gap-3">
                <FoodTile name={available[0]?.name ?? u.items[0]?.name} cuisine={available.length || u.items.length ? undefined : u.restaurant.cuisine} size="lg" />
                <div className="min-w-0 flex-1">
                  <p className="truncate pt-1 font-extrabold text-ink">{u.restaurant.name}</p>
                  <p className="text-xs text-muted">
                    {u.times_ordered === 1 ? "Ordered once" : `Ordered ${u.times_ordered} times`} · last {day(u.last_ordered_at)}
                  </p>
                  <p className="mt-1.5 line-clamp-2 text-sm text-ink/80">
                    {available.map((i) => `${i.quantity} × ${i.name}`).join(", ")}
                  </p>
                </div>
                {!u.orderable && <Pill tone="red">Closed now</Pill>}
              </div>
              {left > 0 && (
                <p className="mt-1 text-[11px] text-amber-700">
                  {left} dish{left === 1 ? "" : "es"} left out: no longer suit{left === 1 ? "s" : ""} your diet or allergies
                </p>
              )}
              <div className="mt-auto flex items-center gap-2 pt-3">
                <span className="mr-auto pl-1 text-base font-extrabold tabular-nums text-ink">{rupees(u.subtotal)}</span>
                <Button size="sm" variant="secondary" onClick={() => onAsk(`Order my usual from ${u.restaurant.name}`)}>
                  <Sparkles className="size-3.5" aria-hidden /> Ask Genie
                </Button>
                <Button size="sm" onClick={() => reorder(u)} disabled={!u.orderable || busy !== null} aria-label={`Add my usual from ${u.restaurant.name} to cart`}>
                  {busy === u.order_id ? <Spinner /> : "Add to cart"}
                </Button>
              </div>
            </div>
          );
        })}
      </div>
    </section>
  );
}

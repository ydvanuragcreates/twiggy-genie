"use client";

import { Bike, Check, CheckCheck, ChefHat, CircleX, ClipboardCheck, MapPin, PartyPopper } from "lucide-react";
import { useEffect, useState } from "react";

import { api, ApiError } from "@/lib/api";
import { useCart } from "@/lib/cart";
import { subscribeOrder } from "@/lib/orderStream";
import { cn, rupees, STATUS_LABEL, time } from "@/lib/format";
import { ORDER_STEPS, type Order, type OrderStatus } from "@/lib/types";

import { Button, FoodTile, Notice } from "./ui";

const STEP_ICON: Record<OrderStatus, React.ComponentType<{ className?: string }>> = {
  PLACED: ClipboardCheck,
  ACCEPTED: CheckCheck,
  PREPARING: ChefHat,
  OUT_FOR_DELIVERY: Bike,
  DELIVERED: PartyPopper,
  CANCELLED: CircleX,
};

const HEADLINE: Record<OrderStatus, string> = {
  PLACED: "Order placed",
  ACCEPTED: "The restaurant accepted your order",
  PREPARING: "Your food is being prepared",
  OUT_FOR_DELIVERY: "Your order is on the way",
  DELIVERED: "Delivered. Enjoy your meal!",
  CANCELLED: "This order was cancelled",
};

/** An order with its lifecycle, updated live (pushed by the server) while it is still moving. */
export function OrderTracker({ initial, compact = false }: { initial: Order; compact?: boolean }) {
  const [polled, setOrder] = useState<Order | null>(null);
  const [error, setError] = useState<string | null>(null);
  const { refreshOrders } = useCart();
  // Whichever copy has seen more of the lifecycle (the prop is refreshed by the parent too).
  const order =
    polled && polled.id === initial.id && polled.history.length >= initial.history.length ? polled : initial;
  const finished = order.status === "DELIVERED" || order.status === "CANCELLED";

  useEffect(() => {
    if (finished) return;
    return subscribeOrder(order.id, setOrder);
  }, [order.id, finished]);

  // Once it's delivered or cancelled, refresh the order list (the cart panel's "On the way").
  useEffect(() => {
    if (finished && polled) refreshOrders();
  }, [finished, polled, refreshOrders]);

  async function cancel() {
    if (!window.confirm("Cancel this order?")) return;
    try {
      setOrder(await api.cancelOrder(order.id));
      refreshOrders();
    } catch (e) {
      setError(e instanceof ApiError ? e.message : "Could not cancel");
    }
  }

  const reached = new Map(order.history.map((h) => [h.status, h.at]));
  const currentIndex = ORDER_STEPS.indexOf(order.status);
  const cancelled = order.status === "CANCELLED";
  const delivered = order.status === "DELIVERED";
  const HeadIcon = STEP_ICON[order.status];
  const items = order.items.map((i) => `${i.quantity} × ${i.dish_name}`).join(", ");

  if (compact)
    return (
      <div className="rounded-xl border border-line bg-surface p-3">
        <div className="flex items-center gap-2.5">
          <span
            className={cn(
              "flex size-9 shrink-0 items-center justify-center rounded-full",
              cancelled ? "bg-red-50 text-red-600" : "bg-brand-50 text-brand-600",
            )}
          >
            <HeadIcon className="size-4" />
          </span>
          <div className="min-w-0 flex-1">
            <p className="truncate text-sm font-semibold text-ink">{order.restaurant_name}</p>
            <p className="truncate text-xs text-muted">{STATUS_LABEL[order.status]}</p>
          </div>
          {!finished && (
            <div className="shrink-0 text-right">
              <p className="text-[10px] font-medium uppercase tracking-wide text-muted/70">Arrives</p>
              <p className="whitespace-nowrap text-sm font-bold text-ink">{time(order.estimated_delivery_at)}</p>
            </div>
          )}
        </div>
        {!cancelled && (
          <div className="mt-2.5 flex gap-1" role="img" aria-label={`Order progress: ${STATUS_LABEL[order.status]}`}>
            {ORDER_STEPS.map((s, i) => (
              <span key={s} className={cn("h-1 flex-1 rounded-full", i <= currentIndex ? "bg-brand-500" : "bg-cream-200")} />
            ))}
          </div>
        )}
        {order.cancellable && (
          <button onClick={cancel} className="mt-2 text-xs font-medium text-muted hover:text-red-700">
            Cancel order
          </button>
        )}
        {error && (
          <div className="mt-2">
            <Notice onClose={() => setError(null)}>{error}</Notice>
          </div>
        )}
      </div>
    );

  const notes = new Map(order.history.map((h) => [h.status, h.note]));
  return (
    <div className="max-w-md overflow-hidden rounded-2xl border border-line bg-surface">
      <div className="flex items-start gap-3 border-b border-line px-4 py-3.5">
        <span
          className={cn(
            "flex size-10 shrink-0 items-center justify-center rounded-xl",
            cancelled ? "bg-red-50 text-red-600" : delivered ? "bg-green-50 text-success" : "bg-brand-50 text-brand-600",
          )}
        >
          <HeadIcon className="size-5" />
        </span>
        <div className="min-w-0 flex-1">
          <p className="font-bold leading-tight text-ink">{HEADLINE[order.status]}</p>
          <p className="mt-0.5 truncate text-xs text-muted">
            {order.restaurant_name} · {rupees(order.pricing.total)} · placed {time(order.placed_at)}
          </p>
        </div>
        {!finished && (
          <div className="shrink-0 text-right">
            <p className="text-[11px] text-muted">Arrives by</p>
            <p className="whitespace-nowrap text-lg font-bold leading-tight tabular-nums">{time(order.estimated_delivery_at)}</p>
          </div>
        )}
      </div>

      <div className="px-4 py-4">
        <div className="flex items-center gap-2.5">
          <FoodTile name={order.items[0]?.dish_name} size="sm" />
          <p className="min-w-0 flex-1 text-sm text-ink/80">{items}</p>
        </div>

        {cancelled ? (
          <p className="mt-4 rounded-xl bg-red-50 px-3 py-2 text-sm text-red-800">
            Cancelled{reached.has("CANCELLED") ? ` at ${time(reached.get("CANCELLED")!)}` : ""}
            {notes.get("CANCELLED") ? `: ${notes.get("CANCELLED")}` : "."}
          </p>
        ) : (
          <ol className="mt-4" aria-label="Order progress">
            {ORDER_STEPS.map((s, i) => {
              const done = i < currentIndex || (i === currentIndex && delivered);
              const current = i === currentIndex && !delivered;
              const last = i === ORDER_STEPS.length - 1;
              return (
                <li key={s} className="relative flex gap-3 pb-4 last:pb-0" aria-current={current ? "step" : undefined}>
                  {!last && <span className={cn("absolute left-[11px] top-6 h-[calc(100%-1.25rem)] w-0.5", i < currentIndex ? "bg-brand-500" : "bg-line")} aria-hidden />}
                  <span
                    className={cn(
                      "relative flex size-6 shrink-0 items-center justify-center rounded-full",
                      done ? "bg-brand-500 text-white" : current ? "bg-brand-50 ring-2 ring-brand-500" : "border-2 border-line bg-surface",
                    )}
                    aria-hidden
                  >
                    {done && <Check className="size-3.5" strokeWidth={3} />}
                    {current && <span className="size-2 animate-pulse rounded-full bg-brand-500" />}
                  </span>
                  <div className="flex min-w-0 flex-1 items-baseline justify-between gap-2 pt-0.5">
                    <p className={cn("text-sm", done || current ? "font-semibold text-ink" : "text-muted")}>
                      {STATUS_LABEL[s]}
                      <span className="sr-only">{done ? " (done)" : current ? " (current)" : " (not yet)"}</span>
                    </p>
                    {reached.has(s) && <p className="shrink-0 text-xs tabular-nums text-muted">{time(reached.get(s)!)}</p>}
                  </div>
                </li>
              );
            })}
          </ol>
        )}

        <div className="mt-4 flex flex-wrap items-center justify-between gap-2 border-t border-line pt-3">
          <p className="inline-flex min-w-0 items-center gap-1 text-xs text-muted">
            <MapPin className="size-3.5 shrink-0" aria-hidden />
            <span className="truncate">Delivering to {order.delivery_to}</span>
          </p>
          {order.cancellable && (
            <Button size="sm" variant="danger" onClick={cancel}>
              Cancel order
            </Button>
          )}
        </div>
        {error && (
          <div className="mt-2">
            <Notice onClose={() => setError(null)}>{error}</Notice>
          </div>
        )}
      </div>
    </div>
  );
}

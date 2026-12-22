"use client";

import { Clock, MapPin, Minus, Plus, ShieldCheck, ShoppingBag, Trash2, X } from "lucide-react";
import Image from "next/image";
import Link from "next/link";
import { useState } from "react";

import { api } from "@/lib/api";
import { useAuth } from "@/lib/auth";
import { useCart } from "@/lib/cart";
import { rupees } from "@/lib/format";
import { categoryPhoto } from "@/lib/photos";
import { useToast } from "@/lib/toast";

import { ConfirmOrderDialog } from "./ConfirmOrderDialog";
import { OrderTracker } from "./OrderTracker";
import { Button, FoodTile, Notice, VegMark } from "./ui";

/** The live cart, always from the server (every change goes through the cart API). */
export function CartPanel({ onClose }: { onClose?: () => void }) {
  const { cart, orders, error, mutate, clearError } = useCart();
  const toast = useToast();
  const { user } = useAuth();
  const where = [user?.profile.address_line, user?.profile.city].filter(Boolean).join(", ");
  const [confirming, setConfirming] = useState(false);
  const active = orders.filter((o) => o.status !== "DELIVERED" && o.status !== "CANCELLED");
  const empty = !cart || cart.items.length === 0;

  async function remove(dishId: string, name: string) {
    if (await mutate(() => api.removeItem(dishId))) toast(`Removed ${name}`, "info");
  }

  return (
    <aside className="flex min-h-0 w-full flex-col border-l border-line bg-surface" aria-label="Your cart">
      <div className="flex h-16 shrink-0 items-center gap-2.5 border-b border-line px-5">
        <span className="flex size-8 items-center justify-center rounded-lg bg-brand-50 text-brand-600">
          <ShoppingBag className="size-4" aria-hidden />
        </span>
        <h2 className="text-base font-bold">Your cart</h2>
        {!empty && (
          <span className="rounded-full bg-brand-500 px-2 py-0.5 text-[11px] font-bold tabular-nums text-white">
            {cart.item_count} item{cart.item_count === 1 ? "" : "s"}
          </span>
        )}
        <div className="ml-auto flex items-center gap-1">
          {!empty && (
            <button
              onClick={() => mutate(api.clearCart)}
              className="rounded-lg px-2 py-1 text-xs font-medium text-muted hover:bg-canvas hover:text-red-700"
            >
              Clear
            </button>
          )}
          {onClose && (
            <button onClick={onClose} className="rounded-lg p-1.5 text-muted hover:bg-canvas hover:text-ink" aria-label="Close cart">
              <X className="size-5" />
            </button>
          )}
        </div>
      </div>

      <div className="min-h-0 flex-1 overflow-y-auto">
        {error && (
          <div className="px-4 pt-4">
            <Notice onClose={clearError}>{error}</Notice>
          </div>
        )}

        {empty ? (
          <div className="px-5 py-6">
            <div className="flex flex-col items-center text-center">
              <div className="flex -space-x-3" aria-hidden>
                {["biryani", "dosa", "paneer"].map((k, n) => {
                  const src = categoryPhoto(k);
                  return (
                    <span
                      key={k}
                      className="relative block size-14 overflow-hidden rounded-full bg-cream-200 ring-4 ring-surface"
                      style={{ zIndex: 3 - n }}
                    >
                      {src && <Image src={src} alt="" fill sizes="56px" className="object-cover" />}
                    </span>
                  );
                })}
              </div>
              <p className="mt-4 font-bold text-ink">Your cart is waiting for something delicious.</p>
              <p className="mt-1 text-sm text-muted">Ask Genie for ideas, or tap Add on any dish.</p>
            </div>

            <ol className="mt-6 space-y-3 rounded-2xl bg-canvas p-4 text-sm">
              {[
                ["Tell Genie what you crave", "Or add dishes yourself from Explore."],
                ["Review your order", "Every dish is checked against your diet and allergies."],
                ["Confirm to place it", "Nothing is ordered until you say yes."],
              ].map(([title, text], n) => (
                <li key={title} className="flex gap-3">
                  <span className="flex size-6 shrink-0 items-center justify-center rounded-full bg-surface text-xs font-bold text-brand-600 ring-1 ring-line">
                    {n + 1}
                  </span>
                  <span>
                    <span className="block font-semibold text-ink">{title}</span>
                    <span className="block text-xs text-muted">{text}</span>
                  </span>
                </li>
              ))}
            </ol>

            <Link
              href="/profile"
              className="mt-3 flex items-center gap-3 rounded-2xl border border-line p-3 text-sm transition hover:border-brand-300"
            >
              <MapPin className="size-4 shrink-0 text-brand-500" aria-hidden />
              <span className="min-w-0 flex-1">
                <span className="block text-xs text-muted">Delivering to</span>
                <span className="block truncate font-semibold text-ink">{where || "Add your address"}</span>
              </span>
              <span className="text-xs font-semibold text-brand-600">Change</span>
            </Link>
          </div>
        ) : (
          <div className="px-5 py-4">
            {cart.restaurant && (
              <div className="flex items-center gap-3 rounded-2xl bg-canvas p-3">
                <FoodTile cuisine={cart.restaurant.cuisine} size="sm" />
                <div className="min-w-0">
                  <p className="truncate font-semibold">{cart.restaurant.name}</p>
                  <p className="flex items-center gap-1 text-xs text-muted">
                    {cart.restaurant.cuisine}
                    {cart.eta_minutes != null && (
                      <>
                        <span aria-hidden>·</span>
                        <Clock className="size-3" aria-hidden /> {cart.eta_minutes} min
                      </>
                    )}
                  </p>
                </div>
              </div>
            )}

            <ul className="mb-3 mt-1 divide-y divide-line">
              {cart.items.map((i) => (
                <li key={i.dish_id} className="flex gap-3 py-3.5">
                  <FoodTile name={i.name} size="md" />
                  <div className="min-w-0 flex-1">
                    <div className="flex items-start gap-1.5">
                      <VegMark type={i.veg_type} className="mt-0.5" />
                      <p className="text-sm font-medium leading-snug">{i.name}</p>
                    </div>
                    <p className="mt-0.5 text-xs text-muted">{rupees(i.unit_price)} each</p>
                    <div className="mt-2 flex items-center justify-between gap-2">
                      <div className="flex items-center rounded-lg border border-line" role="group" aria-label={`Quantity of ${i.name}`}>
                        <button
                          className="flex size-7 items-center justify-center rounded-l-lg text-brand-600 hover:bg-brand-50 disabled:text-muted/50"
                          onClick={() => mutate(() => api.setQuantity(i.dish_id, i.quantity - 1))}
                          disabled={i.quantity <= 1}
                          aria-label={`One less ${i.name}`}
                        >
                          <Minus className="size-3.5" strokeWidth={2.5} />
                        </button>
                        <span className="w-7 text-center text-sm font-semibold tabular-nums" aria-live="polite">
                          {i.quantity}
                        </span>
                        <button
                          className="flex size-7 items-center justify-center rounded-r-lg text-brand-600 hover:bg-brand-50 disabled:text-muted/50"
                          onClick={() => mutate(() => api.setQuantity(i.dish_id, i.quantity + 1))}
                          disabled={i.quantity >= 50}
                          aria-label={`One more ${i.name}`}
                        >
                          <Plus className="size-3.5" strokeWidth={2.5} />
                        </button>
                      </div>
                      <span className="text-sm font-semibold tabular-nums">{rupees(i.line_total)}</span>
                    </div>
                  </div>
                  <button
                    onClick={() => remove(i.dish_id, i.name)}
                    className="self-start rounded-lg p-1 text-muted hover:bg-canvas hover:text-red-700"
                    aria-label={`Remove ${i.name}`}
                    title="Remove"
                  >
                    <Trash2 className="size-4" />
                  </button>
                </li>
              ))}
            </ul>

            <h3 className="mb-2 text-xs font-bold uppercase tracking-wider text-muted/80">Bill details</h3>
            <dl className="space-y-1.5 rounded-2xl bg-canvas p-3.5 text-sm">
              <div className="flex justify-between text-muted">
                <dt>Subtotal</dt>
                <dd className="tabular-nums">{rupees(cart.pricing.subtotal)}</dd>
              </div>
              <div className="flex justify-between text-muted">
                <dt>Delivery fee</dt>
                <dd className="tabular-nums">{cart.pricing.delivery_fee ? rupees(cart.pricing.delivery_fee) : <span className="font-medium text-success">Free</span>}</dd>
              </div>
              {cart.pricing.taxes > 0 && (
                <div className="flex justify-between text-muted">
                  <dt>Taxes</dt>
                  <dd className="tabular-nums">{rupees(cart.pricing.taxes)}</dd>
                </div>
              )}
              <div className="mt-1 flex justify-between border-t border-dashed border-line pt-2 text-base font-bold">
                <dt>Total</dt>
                <dd className="tabular-nums">{rupees(cart.pricing.total)}</dd>
              </div>
            </dl>

            {cart.warnings.length > 0 && (
              <div className="mt-3 space-y-1.5">
                {cart.warnings.map((w) => (
                  <Notice key={w} tone="amber">
                    {w}
                  </Notice>
                ))}
              </div>
            )}
          </div>
        )}

        {active.length > 0 && (
          <div className="border-t border-line px-5 py-4">
            <h3 className="mb-2 text-sm font-semibold">On the way</h3>
            <div className="space-y-2">
              {active.map((o) => (
                <OrderTracker key={o.id} initial={o} compact />
              ))}
            </div>
          </div>
        )}
      </div>

      {!empty && (
        <div className="shrink-0 border-t border-line p-4">
          <Button size="lg" className="w-full justify-between" onClick={() => setConfirming(true)}>
            <span>Review order</span>
            <span className="tabular-nums">{rupees(cart.pricing.total)}</span>
          </Button>
          <p className="mt-2 flex items-center justify-center gap-1 text-[11px] text-muted">
            <ShieldCheck className="size-3" aria-hidden /> You&apos;ll see the full order before anything is placed
          </p>
        </div>
      )}

      {confirming && <ConfirmOrderDialog onClose={() => setConfirming(false)} />}
    </aside>
  );
}

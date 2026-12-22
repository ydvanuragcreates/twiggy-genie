"use client";

import { Clock, MapPin, ShieldCheck } from "lucide-react";

import { useAuth } from "@/lib/auth";
import { allergenLabel, rupees, time } from "@/lib/format";
import { DIETS, type OrderPreview } from "@/lib/types";

import { FoodTile, VegMark } from "./ui";

/**
 * Everything in an order before it is placed, from the server's preview: restaurant, dishes,
 * quantities, bill, delivery address, and the diet rules the dishes were checked against.
 * Used by the cart's review dialog and by Genie's preview card in the chat.
 */
export function OrderSummary({ preview: p }: { preview: OrderPreview }) {
  const { user } = useAuth();
  const c = p.cart;
  const diet = DIETS.find((d) => d.value === user?.profile.diet)?.label;
  const rules = [diet, ...(user?.profile.allergens ?? []).map((a) => `no ${allergenLabel(a)}`)].filter(Boolean);
  return (
    <div className="text-sm">
      <div className="flex items-center gap-3">
        {c.restaurant && <FoodTile cuisine={c.restaurant.cuisine} size="md" />}
        <div className="min-w-0">
          <p className="truncate text-base font-bold text-ink">{c.restaurant?.name}</p>
          <p className="text-xs text-muted">
            {c.restaurant?.cuisine}
            {c.eta_minutes != null && (
              <span className="ml-2 inline-flex items-center gap-1">
                <Clock className="size-3" aria-hidden /> about {c.eta_minutes} min
              </span>
            )}
          </p>
        </div>
      </div>

      <ul className="mt-4 divide-y divide-line border-y border-line">
        {c.items.map((i) => (
          <li key={i.dish_id} className="flex items-center gap-3 py-2.5">
            <VegMark type={i.veg_type} />
            <span className="min-w-0 flex-1">
              <span className="block truncate font-medium text-ink">{i.name}</span>
              <span className="text-xs text-muted">
                {i.quantity} × {rupees(i.unit_price)}
              </span>
            </span>
            <span className="font-semibold tabular-nums text-ink">{rupees(i.line_total)}</span>
          </li>
        ))}
      </ul>

      <dl className="mt-3 space-y-1">
        <Row label="Item total" value={rupees(c.pricing.subtotal)} />
        <Row label="Delivery fee" value={c.pricing.delivery_fee ? rupees(c.pricing.delivery_fee) : "Free"} />
        {c.pricing.taxes > 0 && <Row label="Taxes" value={rupees(c.pricing.taxes)} />}
        <div className="flex items-baseline justify-between pt-1.5">
          <dt className="font-semibold text-ink">To pay</dt>
          <dd className="text-xl font-extrabold tabular-nums text-ink">{rupees(c.pricing.total)}</dd>
        </div>
      </dl>

      <div className="mt-4 space-y-1.5 rounded-xl bg-canvas p-3 text-xs text-ink/80">
        <p className="flex items-start gap-2">
          <MapPin className="mt-px size-3.5 shrink-0 text-muted" aria-hidden />
          <span>
            <span className="font-semibold text-ink">Deliver to</span> {p.delivery_to}
          </span>
        </p>
        {rules.length > 0 && (
          <p className="flex items-start gap-2">
            <ShieldCheck className="mt-px size-3.5 shrink-0 text-success" aria-hidden />
            <span>
              <span className="font-semibold text-ink">Checked for</span> {rules.join(", ")}
            </span>
          </p>
        )}
        <p className="pl-5.5 text-muted">Valid until {time(p.expires_at)}, or until the cart changes.</p>
      </div>
    </div>
  );
}

function Row({ label, value }: { label: string; value: string }) {
  return (
    <div className="flex justify-between text-muted">
      <dt>{label}</dt>
      <dd className="tabular-nums">{value}</dd>
    </div>
  );
}

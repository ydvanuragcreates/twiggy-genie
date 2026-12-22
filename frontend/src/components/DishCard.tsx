"use client";

import { Clock, Plus, ShieldAlert } from "lucide-react";
import { useState } from "react";

import { api, ApiError } from "@/lib/api";
import { useCart } from "@/lib/cart";
import { allergenLabel, cn, rupees } from "@/lib/format";
import { useToast } from "@/lib/toast";
import type { Dish } from "@/lib/types";

import { FoodTile, Spice, Spinner, VegMark } from "./ui";

/** Add a dish over REST: the same service and safety checks as Genie's add_to_cart tool. */
function useAddDish(dish: Dish) {
  const { mutate, cart } = useCart();
  const toast = useToast();
  const [busy, setBusy] = useState(false);
  const inCart = cart?.items.find((i) => i.dish_id === dish.id)?.quantity ?? 0;

  async function add() {
    setBusy(true);
    try {
      const ok = await mutate(async () => {
        try {
          return await api.addToCart(dish.id);
        } catch (e) {
          if (e instanceof ApiError && e.code === "different_restaurant") {
            if (window.confirm(`${e.message}\n\nReplace your cart with this dish?`)) {
              return await api.addToCart(dish.id, 1, true);
            }
            throw new ApiError(409, "cancelled", "Cart left unchanged.");
          }
          throw e;
        }
      });
      if (ok) toast(`Added ${dish.name} to cart`);
    } finally {
      setBusy(false);
    }
  }
  return { add, busy, inCart, unsafe: dish.safe_for_user === false };
}

function AddButton({ dish, className }: { dish: Dish; className?: string }) {
  const { add, busy, inCart, unsafe } = useAddDish(dish);
  return (
    <button
      onClick={add}
      disabled={busy || unsafe}
      aria-label={`Add ${dish.name} to cart`}
      className={cn(
        "inline-flex h-9 min-w-[5.5rem] items-center justify-center gap-1 rounded-lg border bg-surface px-3 text-sm font-bold shadow-card transition",
        "hover:bg-brand-50 active:scale-95 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-brand-500",
        "disabled:cursor-not-allowed disabled:text-muted/70 disabled:shadow-none",
        inCart ? "border-brand-300 text-brand-700" : "border-line text-brand-600",
        className,
      )}
    >
      {busy ? <Spinner /> : inCart ? `Add · ${inCart}` : (
        <>
          Add <Plus className="size-3.5" strokeWidth={3} aria-hidden />
        </>
      )}
    </button>
  );
}

function Facts({ dish, restaurantName }: { dish: Dish; restaurantName?: string }) {
  return (
    <div className="flex flex-wrap items-center gap-x-2.5 gap-y-1 text-xs text-muted">
      <Spice level={dish.spice_level} />
      {dish.eta_minutes != null && (
        <span className="inline-flex items-center gap-0.5">
          <Clock className="size-3" aria-hidden /> {dish.eta_minutes} min
        </span>
      )}
      {dish.jain_friendly && <span className="font-semibold text-green-700">Jain</span>}
      {restaurantName && <span className="truncate">{restaurantName}</span>}
    </div>
  );
}

/** A dish as a photo card (menus): photo, veg mark and rating on top, ADD over the photo's edge. */
export function DishCard({ dish, restaurantName }: { dish: Dish; restaurantName?: string }) {
  const unsafe = dish.safe_for_user === false;
  return (
    <div className={cn("flex flex-col overflow-hidden rounded-2xl border border-line bg-surface transition hover:shadow-card", unsafe && "opacity-70")}>
      <div className="relative aspect-[4/3]">
        <FoodTile name={dish.name} size="fill" />
        <div className="absolute inset-x-0 top-0 flex items-start justify-between p-2">
          <span className="rounded-md bg-white/95 p-1 shadow-sm">
            <VegMark type={dish.veg_type} />
          </span>
          <span className="rounded-md bg-white/95 px-1.5 py-0.5 text-[11px] font-bold text-ink shadow-sm">★ {dish.rating.toFixed(1)}</span>
        </div>
        <AddButton dish={dish} className="absolute -bottom-4 left-1/2 -translate-x-1/2" />
      </div>
      <div className="flex flex-1 flex-col px-3 pb-3 pt-6">
        <p className="line-clamp-2 text-sm font-bold leading-snug" title={dish.name}>
          {dish.name}
        </p>
        <p className="mt-1 text-sm font-bold">{rupees(dish.price)}</p>
        <div className="mt-1.5">
          <Facts dish={dish} restaurantName={restaurantName} />
        </div>
        {dish.allergens.length > 0 && <p className="mt-1.5 text-[11px] text-muted">Contains {dish.allergens.map(allergenLabel).join(", ")}</p>}
        {unsafe && (
          <p className="mt-1.5 inline-flex items-center gap-1 text-xs font-semibold text-red-700">
            <ShieldAlert className="size-3.5 shrink-0" aria-hidden />
            {dish.unsafe_reasons?.join(" ") || "Not suitable for you"}
          </p>
        )}
      </div>
    </div>
  );
}

/** A dish as a compact row (inside restaurant cards): thumbnail, name, price, ADD. */
export function DishRow({ dish }: { dish: Dish }) {
  const unsafe = dish.safe_for_user === false;
  return (
    <div className={cn("flex items-center gap-3 py-2.5", unsafe && "opacity-70")}>
      <FoodTile name={dish.name} size="md" />
      <div className="min-w-0 flex-1">
        <div className="flex items-start gap-1.5">
          <VegMark type={dish.veg_type} className="mt-0.75" />
          <p className="line-clamp-2 text-[13px] font-bold leading-snug" title={dish.name}>
            {dish.name}
          </p>
        </div>
        <div className="mt-0.5 flex items-center gap-2 text-xs">
          <span className="font-bold">{rupees(dish.price)}</span>
          <Spice level={dish.spice_level} showNone={false} />
          {dish.jain_friendly && <span className="font-semibold text-green-700">Jain</span>}
        </div>
        {dish.allergens.length > 0 && <p className="mt-0.5 truncate text-[11px] text-muted">Contains {dish.allergens.map(allergenLabel).join(", ")}</p>}
      </div>
      <AddButton dish={dish} className="h-8 min-w-[4.5rem] text-xs" />
    </div>
  );
}

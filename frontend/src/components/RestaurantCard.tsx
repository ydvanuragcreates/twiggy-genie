"use client";

import { ChevronDown, Clock, MapPin } from "lucide-react";
import { useState } from "react";

import { cn } from "@/lib/format";
import type { Dish, Restaurant } from "@/lib/types";

import { DishCard, DishRow } from "./DishCard";
import { FoodTile, Rating } from "./ui";

/** Cover photo with the restaurant's name, rating and ETA over a dark gradient. */
function Cover({ r, eta, photoOf }: { r: Restaurant; eta?: number; photoOf?: string }) {
  return (
    <div className="relative h-36 overflow-hidden">
      <FoodTile name={photoOf} cuisine={photoOf ? undefined : r.cuisine} size="fill" />
      <div className="absolute inset-0 bg-linear-to-t from-black/80 via-black/25 to-transparent" />
      {!r.orderable && (
        <span className="absolute left-3 top-3 rounded-full bg-red-600 px-2.5 py-0.5 text-[11px] font-bold text-white">Closed now</span>
      )}
      <div className="absolute inset-x-0 bottom-0 p-3 text-white">
        <div className="flex items-end justify-between gap-2">
          <p className="truncate text-lg font-bold leading-tight" title={r.name}>
            {r.name}
          </p>
          <Rating value={r.rating} className="shrink-0" />
        </div>
        <p className="mt-0.5 flex items-center gap-2 text-xs font-medium text-white/85">
          <span>{r.cuisine}</span>
          {eta != null && r.orderable && (
            <span className="inline-flex items-center gap-0.5">
              <Clock className="size-3" aria-hidden /> {eta} min
            </span>
          )}
          <span className="inline-flex items-center gap-0.5">
            <MapPin className="size-3" aria-hidden /> {r.distance_km.toFixed(1)} km
          </span>
          <span className="tracking-tight">{"₹".repeat(r.price_band)}</span>
        </p>
      </div>
    </div>
  );
}

/** A restaurant in search results: cover photo, then its matching dishes as compact rows. */
export function RestaurantCard({
  r,
  eta,
  dishes,
  matching,
  className,
  onOpenMenu,
}: {
  r: Restaurant;
  eta?: number;
  dishes: Dish[];
  matching?: number;
  className?: string;
  /** Shows a "View full menu" button (Explore page). */
  onOpenMenu?: () => void;
}) {
  const [open, setOpen] = useState(false);
  const shown = open ? dishes : dishes.slice(0, 2);
  return (
    <div className={cn("flex flex-col overflow-hidden rounded-2xl border border-line bg-surface transition hover:shadow-card", className)}>
      <Cover r={r} eta={eta} photoOf={dishes[0]?.name} />
      <div className="divide-y divide-line px-3">
        {shown.map((d) => (
          <DishRow key={d.id} dish={d} />
        ))}
      </div>
      {dishes.length > 2 && (
        <button
          onClick={() => setOpen(!open)}
          className="mx-3 mb-3 mt-1 inline-flex items-center justify-center gap-1 rounded-lg bg-canvas py-2 text-xs font-semibold text-ink hover:bg-cream-200"
        >
          <ChevronDown className={cn("size-3.5 transition-transform", open && "rotate-180")} aria-hidden />
          {open ? "Show fewer" : `${dishes.length - 2} more dish${dishes.length - 2 === 1 ? "" : "es"}`}
          {matching != null && matching > dishes.length && !open ? ` · ${matching} match` : ""}
        </button>
      )}
      {onOpenMenu && (
        <button
          onClick={onOpenMenu}
          className="mx-3 mb-3 mt-auto inline-flex items-center justify-center gap-1 rounded-lg border border-line py-2 text-xs font-semibold text-brand-700 hover:bg-brand-50"
        >
          View full menu
        </button>
      )}
    </div>
  );
}

/** A full menu: the restaurant's cover, then dishes as a grid of photo cards. */
export function MenuView({ r, dishes, eta }: { r: Restaurant; dishes: Dish[]; eta?: number }) {
  const [open, setOpen] = useState(false);
  const shown = open ? dishes : dishes.slice(0, 6);
  return (
    <div className="overflow-hidden rounded-2xl border border-line bg-surface">
      <Cover r={r} eta={eta} />
      <div className="grid grid-cols-2 gap-3 p-3 sm:grid-cols-3">
        {shown.map((d) => (
          <DishCard key={d.id} dish={d} />
        ))}
      </div>
      {dishes.length > 6 && (
        <button onClick={() => setOpen(!open)} className="mx-3 mb-3 w-[calc(100%-1.5rem)] rounded-lg border border-line bg-surface py-2 text-xs font-semibold hover:bg-brand-50">
          {open ? "Show fewer" : `Show all ${dishes.length} dishes`}
        </button>
      )}
    </div>
  );
}

/** Kept for places that only need the header line (cart, preview). */
export function RestaurantHeader({ r }: { r: Restaurant }) {
  return (
    <div className="flex items-center gap-3">
      <FoodTile cuisine={r.cuisine} size="sm" />
      <div className="min-w-0">
        <p className="truncate font-bold">{r.name}</p>
        <p className="text-xs text-muted">{r.cuisine}</p>
      </div>
    </div>
  );
}

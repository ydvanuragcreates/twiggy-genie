"use client";

import { ArrowLeft, Search, ShieldCheck, Star, Timer, UtensilsCrossed } from "lucide-react";
import { useEffect, useState } from "react";

import { MenuView, RestaurantCard } from "@/components/RestaurantCard";
import { HeroBanner } from "@/components/HeroBanner";
import { Shell } from "@/components/Shell";
import { Notice } from "@/components/ui";
import { api, ApiError, type RestaurantFilters } from "@/lib/api";
import { useAuth } from "@/lib/auth";
import { cn } from "@/lib/format";
import type { MenuResult, SearchResult } from "@/lib/types";

const SORTS = [
  { value: "rating", label: "Top rated" },
  { value: "eta", label: "Fastest" },
  { value: "price", label: "Lowest price" },
] as const;

/**
 * Browse restaurants without the chat: the same search and menu endpoints Genie's tools use, so
 * only open restaurants and dishes that suit the user's diet and allergies are shown.
 */
export default function ExplorePage() {
  const { user } = useAuth();
  const [cuisines, setCuisines] = useState<string[]>([]);
  const [text, setText] = useState("");
  const [filters, setFilters] = useState<RestaurantFilters>({ sort: "rating", limit: 24 });
  const [result, setResult] = useState<SearchResult | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [menu, setMenu] = useState<{ id: string; data: MenuResult | null } | null>(null);

  useEffect(() => {
    if (!user) return;
    api.cuisines().then(setCuisines).catch(() => {});
  }, [user]);

  // Search as the user types (debounced) or changes a filter.
  useEffect(() => {
    if (!user) return;
    let live = true;
    const t = window.setTimeout(() => {
      setResult(null);
      setError(null);
      api
        .searchRestaurants({ ...filters, query: text.trim() || undefined })
        .then((r) => live && setResult(r))
        .catch((e) => live && setError(e instanceof ApiError ? e.message : "Could not load restaurants. Check your connection."));
    }, 300);
    return () => {
      live = false;
      window.clearTimeout(t);
    };
  }, [user, filters, text]);

  function openMenu(id: string) {
    setMenu({ id, data: null });
    api
      .menu(id)
      .then((data) => setMenu({ id, data }))
      .catch((e) => {
        setMenu(null);
        setError(e instanceof ApiError ? e.message : "Could not load the menu.");
      });
  }

  const set = (patch: Partial<RestaurantFilters>) => setFilters((f) => ({ ...f, ...patch }));
  const chip = (active: boolean) =>
    cn(
      "inline-flex shrink-0 items-center gap-1.5 rounded-lg border px-3 py-1.5 text-sm font-medium transition",
      active ? "border-brand-500 bg-brand-50 text-brand-700" : "border-line bg-surface text-ink/80 hover:border-cream-300 hover:text-ink",
    );

  return (
    <Shell withCart>
      <div className="min-h-0 flex-1 overflow-y-auto">
        <div className="mx-auto max-w-4xl px-4 py-8 sm:px-6">
          {menu ? (
            <>
              <button onClick={() => setMenu(null)} className="mb-4 inline-flex items-center gap-1.5 text-sm font-semibold text-muted hover:text-ink">
                <ArrowLeft className="size-4" aria-hidden /> All restaurants
              </button>
              {menu.data ? (
                <>
                  <MenuView r={menu.data.restaurant} dishes={menu.data.dishes} />
                  {menu.data.hidden_unsafe > 0 && (
                    <p className="mt-3 flex items-center gap-1.5 text-sm text-muted">
                      <ShieldCheck className="size-4 text-success" aria-hidden />
                      {menu.data.hidden_unsafe} dishes are hidden because they don&apos;t suit your diet or allergies.
                    </p>
                  )}
                </>
              ) : (
                <div className="space-y-3" aria-label="Loading menu">
                  <div className="skeleton h-36 rounded-2xl" />
                  <div className="grid grid-cols-2 gap-3 sm:grid-cols-3">
                    {[0, 1, 2, 3, 4, 5].map((i) => (
                      <div key={i} className="skeleton h-56 rounded-2xl" />
                    ))}
                  </div>
                </div>
              )}
            </>
          ) : (
            <>
              <HeroBanner
                compact
                title="Explore restaurants"
                subtitle={<>Open now{user?.profile.city ? ` in ${user.profile.city}` : ""}, showing only dishes that fit your preferences.</>}
              />

              <div className="mt-5 flex items-center gap-2 rounded-xl border border-line bg-surface px-3 focus-within:border-brand-300 focus-within:ring-4 focus-within:ring-brand-500/10">
                <Search className="size-4 text-muted" aria-hidden />
                <label htmlFor="explore-search" className="sr-only">
                  Search dishes or restaurants
                </label>
                <input
                  id="explore-search"
                  value={text}
                  onChange={(e) => setText(e.target.value)}
                  maxLength={100}
                  placeholder="Search dishes or restaurants, like dosa or biryani"
                  className="h-11 flex-1 bg-transparent text-[15px] placeholder:text-muted/70 focus:outline-none"
                />
              </div>

              <div className="no-scrollbar -mx-4 mt-4 flex gap-2 overflow-x-auto px-4 sm:mx-0 sm:flex-wrap sm:px-0" role="group" aria-label="Filters">
                {SORTS.map((s) => (
                  <button key={s.value} className={chip(filters.sort === s.value)} aria-pressed={filters.sort === s.value} onClick={() => set({ sort: s.value })}>
                    {s.label}
                  </button>
                ))}
                <span className="mx-1 w-px shrink-0 bg-line" aria-hidden />
                <button className={chip(filters.max_eta_minutes === 30)} aria-pressed={filters.max_eta_minutes === 30} onClick={() => set({ max_eta_minutes: filters.max_eta_minutes === 30 ? undefined : 30 })}>
                  <Timer className="size-3.5" aria-hidden /> Under 30 min
                </button>
                <button className={chip(filters.min_rating === 4)} aria-pressed={filters.min_rating === 4} onClick={() => set({ min_rating: filters.min_rating === 4 ? undefined : 4 })}>
                  <Star className="size-3.5" aria-hidden /> Rated 4+
                </button>
                <button className={chip(filters.max_price === 200)} aria-pressed={filters.max_price === 200} onClick={() => set({ max_price: filters.max_price === 200 ? undefined : 200 })}>
                  Dishes under ₹200
                </button>
              </div>

              {cuisines.length > 0 && (
                <div className="no-scrollbar -mx-4 mt-2 flex gap-2 overflow-x-auto px-4 sm:mx-0 sm:flex-wrap sm:px-0" role="group" aria-label="Cuisine">
                  <button className={chip(!filters.cuisine)} aria-pressed={!filters.cuisine} onClick={() => set({ cuisine: undefined })}>
                    All cuisines
                  </button>
                  {cuisines.map((c) => (
                    <button key={c} className={chip(filters.cuisine === c)} aria-pressed={filters.cuisine === c} onClick={() => set({ cuisine: filters.cuisine === c ? undefined : c })}>
                      {c}
                    </button>
                  ))}
                </div>
              )}

              <div className="mt-6">
                {error && <Notice>{error}</Notice>}
                {!result && !error && (
                  <div className="grid gap-4 sm:grid-cols-2" aria-label="Loading restaurants">
                    {[0, 1, 2, 3, 4, 5].map((i) => (
                      <div key={i} className="skeleton h-64 rounded-2xl" />
                    ))}
                  </div>
                )}
                {result && result.restaurants.length === 0 && (
                  <div className="flex flex-col items-center rounded-2xl border border-dashed border-line bg-surface px-6 py-14 text-center">
                    <UtensilsCrossed className="size-8 text-muted/60" aria-hidden />
                    <p className="mt-3 font-semibold">No restaurants found</p>
                    <p className="mt-1 max-w-sm text-sm text-muted">Nothing open matches these filters and your preferences. Try fewer filters or another search.</p>
                  </div>
                )}
                {result && result.restaurants.length > 0 && (
                  <>
                    <p className="mb-3 text-sm text-muted">
                      {result.total_matches} restaurant{result.total_matches === 1 ? "" : "s"}
                      {result.total_matches > result.restaurants.length ? `, showing the first ${result.restaurants.length}` : ""}
                    </p>
                    <div className="grid items-start gap-4 sm:grid-cols-2">
                      {result.restaurants.map((r) => (
                        <RestaurantCard key={r.id} r={r} eta={r.eta_minutes} dishes={r.top_dishes} matching={r.matching_dishes} onOpenMenu={() => openMenu(r.id)} />
                      ))}
                    </div>
                  </>
                )}
              </div>
            </>
          )}
        </div>
      </div>
    </Shell>
  );
}

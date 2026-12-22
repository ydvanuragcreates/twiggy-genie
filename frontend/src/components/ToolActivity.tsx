"use client";

import { ArrowLeft, Check, ChevronRight, ReceiptText, ShieldAlert, ShieldCheck, X as XIcon } from "lucide-react";
import { useState } from "react";

import { cn, rupees } from "@/lib/format";
import type { Cart, MenuResult, Order, OrderPreview, SearchResult } from "@/lib/types";

import { OrderTracker } from "./OrderTracker";
import { OrderSummary } from "./OrderSummary";
import { MenuView, RestaurantCard } from "./RestaurantCard";
import { Button, Spinner } from "./ui";

export interface ToolItem {
  id: string;
  name: string;
  args: Record<string, unknown>;
  result?: { ok: boolean; data: unknown; error: { code: string; message: string } | null };
}

const num = (v: unknown) => (typeof v === "number" ? v : undefined);
const str = (v: unknown) => (typeof v === "string" && v ? v : undefined);


/** Dish and restaurant names by id, from results Genie has already received, so steps read "Masala Dosa", not "D0123". */
export type Names = Map<string, string>;

export function collectNames(tools: ToolItem[]): Names {
  const names: Names = new Map();
  for (const t of tools) {
    if (!t.result?.ok || !t.result.data) continue;
    const d = t.result.data;
    if (t.name === "search_restaurants")
      for (const r of (d as SearchResult).restaurants) {
        names.set(r.id, r.name);
        for (const dish of r.top_dishes) names.set(dish.id, dish.name);
      }
    else if (t.name === "get_menu") {
      const m = d as MenuResult;
      names.set(m.restaurant.id, m.restaurant.name);
      for (const dish of m.dishes) names.set(dish.id, dish.name);
    } else if (t.name === "add_to_cart" || t.name === "view_cart")
      for (const i of (d as Cart).items) names.set(i.dish_id, i.name);
  }
  return names;
}

/** A one-line, human-readable description of a tool call. */
function describe(name: string, a: Record<string, unknown>, names: Names): string {
  const nameOf = (id: unknown) => (typeof id === "string" ? (names.get(id) ?? id) : String(id));
  switch (name) {
    case "search_restaurants": {
      const parts = [
        str(a.query) && `"${a.query}"`,
        str(a.city),
        str(a.cuisine),
        str(a.diet),
        num(a.min_spice) != null && `spice ≥ ${a.min_spice}`,
        num(a.max_spice) != null && `spice ≤ ${a.max_spice}`,
        num(a.max_price) != null && `≤ ${rupees(a.max_price as number)}`,
        num(a.max_eta_minutes) != null && `≤ ${a.max_eta_minutes} min`,
        num(a.min_rating) != null && `★ ≥ ${a.min_rating}`,
        Array.isArray(a.exclude_allergens) && a.exclude_allergens.length > 0 && `no ${a.exclude_allergens.join(", ")}`,
      ].filter(Boolean);
      return `Searched restaurants${parts.length ? ` · ${parts.join(", ")}` : ""}`;
    }
    case "get_menu":
      return `Opened the menu of ${nameOf(a.restaurant_id)}${str(a.query) ? ` · "${a.query}"` : ""}`;
    case "add_to_cart":
      if (a.mode === "set" && a.quantity === 0) return `Removed ${nameOf(a.dish_id)} from the cart`;
      if (a.mode === "set") return `Set ${nameOf(a.dish_id)} to ${a.quantity ?? 1} in the cart`;
      return `Added ${a.quantity ?? 1} × ${nameOf(a.dish_id)} to the cart`;
    case "view_cart":
      return "Checked the cart";
    case "preview_order":
      return `Prepared the order preview${num(a.max_total) != null ? ` · budget ${rupees(a.max_total as number)}` : ""}`;
    case "place_order":
      return "Placed the order";
    case "track_order":
      return "Checked the order status";
    case "cancel_order":
      return "Cancelled the order";
    default:
      return name;
  }
}

function summary(item: ToolItem): string | null {
  const d = item.result?.data as Record<string, unknown> | null;
  if (!item.result?.ok || !d) return null;
  if (item.name === "search_restaurants") return `${(d as unknown as SearchResult).total_matches} matching restaurants`;
  if (item.name === "get_menu") return `${(d as unknown as MenuResult).dishes.length} dishes`;
  if (item.name === "add_to_cart" || item.name === "view_cart") {
    const c = d as unknown as Cart;
    return `Cart: ${c.item_count} item${c.item_count === 1 ? "" : "s"} · ${rupees(c.pricing.total)}`;
  }
  return null;
}

/**
 * What Genie did, one row per real tool call (from the stream's tool_call / tool_result events).
 * While any call is running the panel is open; when all are done it folds to one line.
 * A call refused by a safety rule always stays visible.
 */
export function StepList({ items, names }: { items: ToolItem[]; names: Names }) {
  const running = items.some((it) => !it.result);
  const failed = items.filter((it) => it.result && !it.result.ok);
  const [open, setOpen] = useState(false);
  const expanded = open || running;
  return (
    <div className="max-w-xl overflow-hidden rounded-xl border border-line bg-surface text-sm">
      <button
        onClick={() => setOpen(!open)}
        aria-expanded={expanded}
        disabled={running}
        className="flex w-full items-center gap-2.5 px-3 py-2 text-left transition-colors hover:bg-canvas disabled:hover:bg-transparent"
      >
        <span className={cn("flex size-5 shrink-0 items-center justify-center rounded-full", running ? "text-brand-600" : failed.length ? "bg-amber-100 text-amber-700" : "bg-green-50 text-success")}>
          {running ? <Spinner className="size-3.5" /> : failed.length ? <ShieldAlert className="size-3" aria-hidden /> : <Check className="size-3" strokeWidth={3} aria-hidden />}
        </span>
        <span className="min-w-0 flex-1 truncate font-medium text-ink/85">
          {running ? "Genie is finding your food…" : `Genie used ${items.length} tool${items.length === 1 ? "" : "s"}`}
          {!running && failed.length > 0 && <span className="text-amber-700"> · {failed.length} blocked</span>}
        </span>
        {!running && <ChevronRight className={cn("size-4 shrink-0 text-muted transition-transform", open && "rotate-90")} aria-hidden />}
      </button>
      <ol className={cn("space-y-px border-t border-line px-1.5 py-1.5", !expanded && "hidden")} aria-label="What Genie did">
        {items.map((it) => (
          <ToolTrace key={it.id} item={it} names={names} />
        ))}
      </ol>
      {!expanded &&
        failed.map((it) => (
          <p key={it.id} className="flex items-start gap-1.5 border-t border-amber-100 bg-amber-50 px-3 py-2 text-xs text-amber-900">
            <ShieldAlert className="mt-px size-3.5 shrink-0" aria-hidden />
            <span>
              <span className="font-semibold">Blocked by a safety rule:</span> {it.result!.error?.message}
            </span>
          </p>
        ))}
    </div>
  );
}

/** One tool call: status, what it did in plain words, the real tool name and a result summary; arguments on click. */
export function ToolTrace({ item, names }: { item: ToolItem; names: Names }) {
  const [open, setOpen] = useState(false);
  const running = !item.result;
  const refused = item.result && !item.result.ok;
  const sum = summary(item);
  return (
    <li className="text-xs" data-status={running ? "running" : refused ? "refused" : "ok"}>
      <button
        onClick={() => setOpen(!open)}
        aria-expanded={open}
        className="group flex w-full items-start gap-2.5 rounded-lg px-1.5 py-1.5 text-left hover:bg-canvas"
      >
        <span
          className={cn(
            "mt-px flex size-4 shrink-0 items-center justify-center rounded-full",
            running ? "text-brand-600" : refused ? "bg-amber-100 text-amber-700" : "bg-green-50 text-success",
          )}
          aria-hidden
        >
          {running ? <Spinner className="size-3" /> : refused ? <XIcon className="size-2.5" strokeWidth={3} /> : <Check className="size-2.5" strokeWidth={3.5} />}
        </span>
        <span className="min-w-0 flex-1">
          <span className={cn("block", refused ? "text-amber-900" : "text-ink/85")}>
            {describe(item.name, item.args, names)}
            {sum && <span className="text-muted"> · {sum}</span>}
          </span>
          <span className="font-mono text-[10.5px] text-muted/80">
            {item.name}
            {running ? " · running" : refused ? " · failed" : " · done"}
          </span>
        </span>
        <ChevronRight className={cn("mt-0.5 size-3.5 shrink-0 text-muted/50 transition-transform group-hover:text-muted", open && "rotate-90")} aria-hidden />
      </button>
      {refused && (
        <p className="mb-1 ml-8 mr-1.5 rounded-lg bg-amber-50 px-2.5 py-1.5 text-amber-900">
          <span className="font-semibold">Blocked by a safety rule</span> ({item.result!.error?.code}): {item.result!.error?.message}
        </p>
      )}
      {open && (
        <div className="mb-1 ml-8 mr-1.5 overflow-hidden rounded-lg bg-ink text-[11px]">
          <p className="border-b border-white/10 px-2.5 py-1 font-mono text-white/60">arguments</p>
          <pre className="overflow-x-auto p-2.5 font-mono text-white/90">{JSON.stringify(item.args, null, 2)}</pre>
        </div>
      )}
    </li>
  );
}

/** Cards for a tool's result, where a card adds something the text reply doesn't. */
export function ToolResultView({
  item,
  latestPreviewId,
  onQuickReply,
  busy,
}: {
  item: ToolItem;
  latestPreviewId: string | null;
  onQuickReply: (text: string) => void;
  busy: boolean;
}) {
  const r = item.result;
  if (!r?.ok || !r.data) return null;

  if (item.name === "search_restaurants") {
    const res = r.data as SearchResult;
    if (!res.restaurants.length) return null;
    return <SearchResults res={res} />;
  }
  if (item.name === "get_menu") {
    const m = r.data as MenuResult;
    return (
      <div className="space-y-1">
        <MenuView r={m.restaurant} dishes={m.dishes} />
        {m.hidden_unsafe > 0 && (
          <p className="flex items-center gap-1 px-1 text-xs text-muted">
            <ShieldCheck className="size-3.5 text-green-700" aria-hidden />
            {m.hidden_unsafe} dishes hidden because they don&apos;t suit your diet or allergies.
          </p>
        )}
      </div>
    );
  }
  if (item.name === "preview_order") {
    const p = r.data as OrderPreview;
    const actionable = p.confirmation_id === latestPreviewId && !busy;
    return <PreviewCard preview={p} actionable={actionable} onQuickReply={onQuickReply} />;
  }
  if (item.name === "place_order" || item.name === "track_order" || item.name === "cancel_order") {
    return <OrderTracker initial={r.data as Order} />;
  }
  return null;
}

function SearchResults({ res }: { res: SearchResult }) {
  return (
    <div className="-mx-4 sm:mx-0">
      <div className="no-scrollbar flex snap-x snap-mandatory items-start gap-3 overflow-x-auto px-4 pb-3 pt-1 sm:px-0" role="list" aria-label="Matching restaurants">
        {res.restaurants.map((r) => (
          <div key={r.id} role="listitem" className="w-[min(19rem,80vw)] shrink-0 snap-start">
            <RestaurantCard r={r} eta={r.eta_minutes} dishes={r.top_dishes} matching={r.matching_dishes} />
          </div>
        ))}
      </div>
      {res.restaurants.length > 2 && (
        <p className="px-4 text-[11px] text-muted/70 sm:px-0">
          {res.restaurants.length} restaurants · scroll sideways to see them all
        </p>
      )}
    </div>
  );
}

function PreviewCard({
  preview: p,
  actionable,
  onQuickReply,
}: {
  preview: OrderPreview;
  actionable: boolean;
  onQuickReply: (text: string) => void;
}) {
  return (
    <div className="max-w-md rounded-2xl border border-line bg-surface p-4 shadow-card">
      <div className="mb-3 flex items-center justify-between gap-2">
        <p className="inline-flex items-center gap-1.5 text-sm font-bold">
          <ReceiptText className="size-4 text-brand-600" aria-hidden /> Review your order
        </p>
        <span className="inline-flex items-center gap-1 rounded-md bg-cream-200 px-2 py-0.5 text-[11px] font-medium text-ink/80">
          <ShieldCheck className="size-3" aria-hidden /> Not placed yet
        </span>
      </div>
      <OrderSummary preview={p} />
      {p.requires_high_value_ack && (
        <p className="mt-3 rounded-lg bg-amber-50 px-3 py-2 text-xs font-medium text-amber-900">Over ₹2,000: Genie will ask you to confirm twice.</p>
      )}
      {actionable && (
        <div className="mt-4 flex gap-2">
          <Button variant="secondary" onClick={() => onQuickReply("No, not yet")}>
            <ArrowLeft className="size-4" aria-hidden /> Go back
          </Button>
          <Button className="flex-1" onClick={() => onQuickReply("Yes, place the order")}>
            Confirm order · {rupees(p.cart.pricing.total)}
          </Button>
        </div>
      )}
    </div>
  );
}

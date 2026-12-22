"use client";

import { useEffect, useState } from "react";

import { api } from "@/lib/api";
import { cn } from "@/lib/format";
import { ALLERGENS, DIETS, type Allergen, type Diet } from "@/lib/types";

export interface ProfileDraft {
  full_name: string;
  city: string;
  address_line: string;
  diet: Diet | "";
  allergens: Allergen[];
  default_budget: string;
}

export const inputClass =
  "h-11 w-full rounded-xl border border-line bg-white px-3.5 text-ink shadow-sm shadow-stone-900/[0.02] placeholder:text-muted/70 focus:border-brand-400 focus:outline-none focus:ring-4 focus:ring-brand-100";

const DIET_ICON: Record<Diet, string> = { veg: "🥦", egg: "🥚", nonveg: "🍗", jain: "🌿" };

export function Field({ label, hint, children }: { label: string; hint?: string; children: React.ReactNode }) {
  return (
    <div>
      {/* The hint stays outside the label so it doesn't become part of the field's accessible name. */}
      <label className="block">
        <span className="text-sm font-semibold text-ink">{label}</span>
        <div className="mt-1.5">{children}</div>
      </label>
      {hint && <p className="mt-1 text-xs text-muted">{hint}</p>}
    </div>
  );
}

/** Diet, allergies, city, address and budget: the profile Genie and the guardrails work from. */
export function ProfileFields({ draft, onChange }: { draft: ProfileDraft; onChange: (d: ProfileDraft) => void }) {
  const [cities, setCities] = useState<string[]>([]);
  useEffect(() => {
    api.cities().then(setCities).catch(() => setCities([]));
  }, []);
  const set = <K extends keyof ProfileDraft>(k: K, v: ProfileDraft[K]) => onChange({ ...draft, [k]: v });

  return (
    <div className="space-y-4">
      <Field label="Name">
        <input className={inputClass} value={draft.full_name} onChange={(e) => set("full_name", e.target.value)} autoComplete="name" />
      </Field>

      <fieldset>
        <legend className="text-sm font-semibold text-ink">Diet</legend>
        <div className="mt-1.5 grid grid-cols-2 gap-2">
          {DIETS.map((d) => (
            <label
              key={d.value}
              className={cn(
                "flex cursor-pointer items-center gap-2.5 rounded-xl border bg-white px-3 py-2.5 text-sm font-medium transition",
                "has-[:focus-visible]:ring-4 has-[:focus-visible]:ring-brand-100",
                draft.diet === d.value ? "border-brand-400 bg-brand-50 text-brand-900 ring-1 ring-brand-400" : "border-line text-ink/80 hover:border-stone-300",
              )}
            >
              <input type="radio" name="diet" className="size-4 accent-brand-500" checked={draft.diet === d.value} onChange={() => set("diet", d.value)} />
              <span className="text-lg" aria-hidden>
                {DIET_ICON[d.value]}
              </span>
              {d.label}
            </label>
          ))}
        </div>
        <p className="mt-1.5 text-xs text-muted">Dishes outside your diet are never added.</p>
      </fieldset>

      <fieldset>
        <legend className="text-sm font-semibold text-ink">Allergies</legend>
        <div className="mt-1.5 flex flex-wrap gap-2">
          {ALLERGENS.map((a) => {
            const on = draft.allergens.includes(a.value);
            return (
              <label
                key={a.value}
                className={cn(
                  "flex cursor-pointer items-center gap-1.5 rounded-full border px-3 py-1.5 text-sm font-medium transition",
                  "has-[:focus-visible]:ring-4 has-[:focus-visible]:ring-red-100",
                  on ? "border-red-300 bg-red-50 text-red-800" : "border-line bg-white text-ink/80 hover:border-stone-300",
                )}
              >
                <input
                  type="checkbox"
                  className="size-3.5 accent-red-600"
                  checked={on}
                  onChange={() => set("allergens", on ? draft.allergens.filter((x) => x !== a.value) : [...draft.allergens, a.value])}
                />
                {a.label}
              </label>
            );
          })}
        </div>
        <p className="mt-1.5 text-xs text-muted">Dishes with these are hidden and blocked.</p>
      </fieldset>

      <div className="grid gap-4 sm:grid-cols-2">
        <Field label="City">
          <select className={inputClass} value={draft.city} onChange={(e) => set("city", e.target.value)}>
            <option value="">Choose a city</option>
            {cities.map((c) => (
              <option key={c}>{c}</option>
            ))}
          </select>
        </Field>
        <Field label="Usual budget (₹)" hint="Optional.">
          <input
            className={inputClass}
            inputMode="numeric"
            value={draft.default_budget}
            onChange={(e) => set("default_budget", e.target.value.replace(/\D/g, ""))}
          />
        </Field>
      </div>
      <Field label="Delivery address" hint="Optional. Delivery times are estimated from your city centre.">
        <input className={inputClass} value={draft.address_line} onChange={(e) => set("address_line", e.target.value)} autoComplete="street-address" />
      </Field>
    </div>
  );
}

/** The draft as a PATCH body: empty strings become nulls, diet is only sent once chosen. */
export function draftToProfile(d: ProfileDraft) {
  return {
    full_name: d.full_name.trim() || null,
    city: d.city || null,
    address_line: d.address_line.trim() || null,
    allergens: d.allergens,
    default_budget: d.default_budget ? Number(d.default_budget) : null,
    ...(d.diet ? { diet: d.diet } : {}),
  };
}

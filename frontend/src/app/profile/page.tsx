"use client";

import { ShieldCheck } from "lucide-react";
import { useState } from "react";

import { draftToProfile, ProfileFields, type ProfileDraft } from "@/components/ProfileFields";
import { HeroBanner } from "@/components/HeroBanner";
import { Shell } from "@/components/Shell";
import { Button, Notice, Spinner } from "@/components/ui";
import { api, ApiError } from "@/lib/api";
import { useAuth } from "@/lib/auth";
import { useCart } from "@/lib/cart";
import { allergenLabel, cn, rupees } from "@/lib/format";
import { useToast } from "@/lib/toast";
import { DIETS } from "@/lib/types";

export default function ProfilePage() {
  const { user, setUser } = useAuth();
  const { refresh } = useCart();
  const toast = useToast();
  const [edited, setDraft] = useState<ProfileDraft | null>(null);
  const [busy, setBusy] = useState(false);
  const [message, setMessage] = useState<{ tone: "red" | "amber"; text: string } | null>(null);

  const p = user?.profile;
  const draft: ProfileDraft | null =
    edited ??
    (p
      ? {
          full_name: p.full_name ?? "",
          city: p.city ?? "",
          address_line: p.address_line ?? "",
          diet: p.diet ?? "",
          allergens: p.allergens,
          default_budget: p.default_budget ? String(p.default_budget) : "",
        }
      : null);

  async function save(e: React.FormEvent) {
    e.preventDefault();
    if (!draft) return;
    setBusy(true);
    setMessage(null);
    try {
      setUser(await api.updateProfile(draftToProfile(draft)));
      refresh(); // a stricter profile can flag items already in the cart
      setDraft(null);
      toast("Preferences saved. Genie uses them from your next message.");
    } catch (err) {
      setMessage({ tone: "red", text: err instanceof ApiError ? err.message : "Could not save" });
    } finally {
      setBusy(false);
    }
  }

  const diet = DIETS.find((d) => d.value === p?.diet)?.label;
  return (
    <Shell>
      <div className="min-h-0 flex-1 overflow-y-auto">
        <div className="mx-auto max-w-4xl px-4 py-8 sm:px-6">
          <HeroBanner
            compact
            title="Preferences"
            subtitle={
              <span className="flex items-center gap-1.5">
                <ShieldCheck className="size-4 shrink-0 text-green-300" aria-hidden /> Enforced on every order, in this app and in AI assistants.
              </span>
            }
          />

          <div className="mt-6 grid items-start gap-6 lg:grid-cols-[1fr_17rem]">
            <form onSubmit={save} className="order-2 rounded-2xl border border-line bg-surface p-5 sm:p-6 lg:order-1">
              {message && (
                <div className="mb-4">
                  <Notice tone={message.tone}>{message.text}</Notice>
                </div>
              )}
              {draft ? (
                <ProfileFields draft={draft} onChange={setDraft} />
              ) : (
                <div className="space-y-3">
                  {[0, 1, 2, 3].map((i) => (
                    <div key={i} className="skeleton h-12 rounded-xl" />
                  ))}
                </div>
              )}
              <div className="mt-6 flex items-center gap-3 border-t border-line pt-5">
                <Button type="submit" disabled={busy || !draft || !edited}>
                  {busy ? <Spinner /> : "Save preferences"}
                </Button>
                {edited && !busy && (
                  <button type="button" onClick={() => setDraft(null)} className="text-sm font-medium text-muted hover:text-ink">
                    Discard changes
                  </button>
                )}
              </div>
            </form>

            <aside className="order-1 rounded-2xl border border-line bg-surface p-5 lg:order-2 lg:sticky lg:top-0" aria-label="Saved preferences">
              <h2 className="text-sm font-bold">Saved now</h2>
              <dl className="mt-3 space-y-3 text-sm">
                <Saved label="Diet" value={diet ?? "Not set"} tone={diet ? "green" : undefined} />
                <Saved label="Allergies" value={p?.allergens.length ? p.allergens.map(allergenLabel).join(", ") : "None"} tone={p?.allergens.length ? "red" : undefined} />
                <Saved label="City" value={p?.city || "Not set"} />
                <Saved label="Address" value={p?.address_line || "Not set"} />
                <Saved label="Usual budget" value={p?.default_budget ? rupees(p.default_budget) : "Not set"} />
              </dl>
            </aside>
          </div>
        </div>
      </div>
    </Shell>
  );
}

function Saved({ label, value, tone }: { label: string; value: string; tone?: "green" | "red" }) {
  return (
    <div>
      <dt className="text-xs text-muted">{label}</dt>
      <dd className={cn("mt-0.5 font-medium", tone === "green" && "text-green-800", tone === "red" && "text-red-700")}>{value}</dd>
    </div>
  );
}

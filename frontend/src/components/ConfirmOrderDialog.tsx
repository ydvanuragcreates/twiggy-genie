"use client";

import { ArrowLeft, CheckCircle2, ReceiptText, RefreshCw, ShieldCheck, X } from "lucide-react";
import { useCallback, useEffect, useRef, useState } from "react";

import { api, ApiError } from "@/lib/api";
import { useCart } from "@/lib/cart";
import { rupees } from "@/lib/format";
import { useToast } from "@/lib/toast";
import type { Order, OrderPreview } from "@/lib/types";

import { OrderSummary } from "./OrderSummary";
import { OrderTracker } from "./OrderTracker";
import { Button, Notice, Spinner } from "./ui";

const STALE = new Set(["confirmation_expired", "confirmation_invalidated", "confirmation_used", "invalid_confirmation"]);

/**
 * Review and place the cart's order. The server preview issues a single-use, time-limited
 * confirmation id; "Confirm order" sends that id, and the server decides. Nothing is shown as
 * placed unless the server returns the order. Over ₹2,000 a second tick is required.
 */
export function ConfirmOrderDialog({ onClose }: { onClose: () => void }) {
  const { refresh, refreshOrders } = useCart();
  const toast = useToast();
  const [preview, setPreview] = useState<OrderPreview | null>(null);
  const [placed, setPlaced] = useState<Order | null>(null);
  const [ack, setAck] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<{ text: string; stale: boolean } | null>(null);
  const dialogRef = useRef<HTMLDialogElement>(null);

  const load = useCallback(async () => {
    setPreview(null);
    setError(null);
    setAck(false);
    try {
      setPreview(await api.previewOrder());
    } catch (e) {
      setError({ text: e instanceof ApiError ? e.message : "Could not prepare the order. Check your connection and try again.", stale: true });
    }
  }, []);

  useEffect(() => {
    dialogRef.current?.showModal();
    load(); // eslint-disable-line react-hooks/set-state-in-effect -- fetch the preview once on open
  }, [load]);

  async function place() {
    if (!preview) return;
    setBusy(true);
    setError(null);
    try {
      const order = await api.placeOrder(preview.confirmation_id, preview.requires_high_value_ack && ack);
      setPlaced(order);
      toast("Order placed");
      refresh();
      refreshOrders();
    } catch (e) {
      const stale = e instanceof ApiError && STALE.has(e.code);
      setError({ text: e instanceof ApiError ? e.message : "Could not place the order. Nothing was charged; please try again.", stale });
    } finally {
      setBusy(false);
    }
  }

  const close = () => dialogRef.current?.close();
  return (
    <dialog
      ref={dialogRef}
      onClose={onClose}
      className="m-auto max-h-[calc(100dvh-2rem)] w-[min(28rem,calc(100vw-2rem))] overflow-hidden rounded-2xl bg-surface p-0 shadow-lift backdrop:bg-ink/40"
      aria-labelledby="confirm-title"
    >
      <div className="flex max-h-[calc(100dvh-2rem)] flex-col">
        <div className="flex items-center gap-2.5 border-b border-line px-5 py-4">
          {placed ? <CheckCircle2 className="size-5 text-success" aria-hidden /> : <ReceiptText className="size-5 text-brand-600" aria-hidden />}
          <h2 id="confirm-title" className="text-lg font-bold tracking-tight">
            {placed ? "Order placed" : "Review your order"}
          </h2>
          <button onClick={close} className="ml-auto rounded-lg p-1.5 text-muted hover:bg-canvas hover:text-ink" aria-label="Close">
            <X className="size-5" />
          </button>
        </div>

        <div className="min-h-0 flex-1 overflow-y-auto p-5">
          {error && (
            <div className="mb-4">
              <Notice>
                {error.text}
                {error.stale && (
                  <button onClick={load} className="ml-2 inline-flex items-center gap-1 font-semibold underline">
                    <RefreshCw className="size-3.5" aria-hidden /> Refresh preview
                  </button>
                )}
              </Notice>
            </div>
          )}

          {!preview && !error && (
            <div className="space-y-3" aria-label="Preparing your order">
              <div className="skeleton h-12 rounded-xl" />
              <div className="skeleton h-24 rounded-xl" />
              <div className="skeleton h-16 rounded-xl" />
            </div>
          )}

          {placed && <OrderTracker initial={placed} />}

          {preview && !placed && (
            <>
              <OrderSummary preview={preview} />
              {preview.requires_high_value_ack && (
                <label className="mt-3 flex cursor-pointer items-start gap-2.5 rounded-xl bg-amber-50 p-3 text-sm text-amber-900 ring-1 ring-amber-100">
                  <input type="checkbox" className="mt-0.5 size-4 accent-brand-500" checked={ack} onChange={(e) => setAck(e.target.checked)} />
                  <span>
                    This order is over ₹2,000. I confirm I want to spend <strong>{rupees(preview.cart.pricing.total)}</strong>.
                  </span>
                </label>
              )}
            </>
          )}
        </div>

        <div className="border-t border-line bg-surface px-5 py-4">
          {placed ? (
            <Button className="w-full" onClick={close}>
              Done
            </Button>
          ) : (
            <>
              <div className="flex gap-2">
                <Button variant="secondary" onClick={close}>
                  <ArrowLeft className="size-4" aria-hidden /> Go back
                </Button>
                <Button
                  onClick={place}
                  disabled={!preview || busy || (preview.requires_high_value_ack && !ack)}
                  className="flex-1"
                  aria-label={preview ? `Confirm order, ${rupees(preview.cart.pricing.total)}` : "Confirm order"}
                >
                  {busy ? <Spinner /> : preview ? `Confirm order · ${rupees(preview.cart.pricing.total)}` : "Confirm order"}
                </Button>
              </div>
              <p className="mt-2.5 flex items-center justify-center gap-1 text-[11px] text-muted">
                <ShieldCheck className="size-3" aria-hidden /> Nothing is ordered until you confirm.
              </p>
            </>
          )}
        </div>
      </div>
    </dialog>
  );
}

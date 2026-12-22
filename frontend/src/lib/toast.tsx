"use client";

import { CheckCircle2, Info, TriangleAlert, X } from "lucide-react";
import { createContext, useCallback, useContext, useMemo, useState } from "react";

import { cn } from "./format";

type Tone = "success" | "info" | "error";
interface Toast {
  id: number;
  text: string;
  tone: Tone;
}

const Ctx = createContext<((text: string, tone?: Tone) => void) | null>(null);
let next = 0;

/** Small, short-lived confirmations ("Added to cart"). Errors that need action stay inline instead. */
export function ToastProvider({ children }: { children: React.ReactNode }) {
  const [toasts, setToasts] = useState<Toast[]>([]);
  const dismiss = useCallback((id: number) => setToasts((t) => t.filter((x) => x.id !== id)), []);
  const show = useCallback(
    (text: string, tone: Tone = "success") => {
      const id = ++next;
      setToasts((t) => [...t.slice(-2), { id, text, tone }]);
      window.setTimeout(() => dismiss(id), 3200);
    },
    [dismiss],
  );
  const value = useMemo(() => show, [show]);
  return (
    <Ctx.Provider value={value}>
      {children}
      <div
        className="pointer-events-none fixed inset-x-0 bottom-20 z-50 flex flex-col items-center gap-2 px-4 md:bottom-6"
        role="status"
        aria-live="polite"
      >
        {toasts.map((t) => {
          const Icon = t.tone === "success" ? CheckCircle2 : t.tone === "error" ? TriangleAlert : Info;
          return (
            <div
              key={t.id}
              className="pointer-events-auto flex animate-toast items-center gap-2.5 rounded-xl bg-ink py-2.5 pl-3.5 pr-2 text-sm font-medium text-white shadow-lift"
            >
              <Icon className={cn("size-4 shrink-0", t.tone === "success" ? "text-green-400" : t.tone === "error" ? "text-amber-300" : "text-white/70")} aria-hidden />
              {t.text}
              <button onClick={() => dismiss(t.id)} className="rounded-md p-1 text-white/60 hover:text-white" aria-label="Dismiss">
                <X className="size-3.5" />
              </button>
            </div>
          );
        })}
      </div>
    </Ctx.Provider>
  );
}

export function useToast() {
  const v = useContext(Ctx);
  if (!v) throw new Error("useToast must be used inside ToastProvider");
  return v;
}

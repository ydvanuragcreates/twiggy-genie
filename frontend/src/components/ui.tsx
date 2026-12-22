"use client";

import { AlertTriangle, Flame, Info, X } from "lucide-react";
import Image from "next/image";

import { cn, cuisineVisual, dishVisual } from "@/lib/format";
import { cuisinePhoto, dishPhoto } from "@/lib/photos";
import type { VegType } from "@/lib/types";

export function Button({
  variant = "primary",
  size = "md",
  className,
  ...props
}: React.ButtonHTMLAttributes<HTMLButtonElement> & {
  variant?: "primary" | "secondary" | "ghost" | "danger" | "dark";
  size?: "sm" | "md" | "lg";
}) {
  return (
    <button
      {...props}
      className={cn(
        "inline-flex items-center justify-center gap-1.5 rounded-xl font-semibold transition",
        "focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-brand-500",
        "active:scale-[0.98] disabled:cursor-not-allowed disabled:opacity-45 disabled:active:scale-100",
        size === "sm" && "h-8 rounded-lg px-3 text-[13px]",
        size === "md" && "h-10 px-5 text-sm",
        size === "lg" && "h-12 px-5 text-[15px]",
        variant === "primary" && "bg-brand-500 text-white shadow-sm hover:bg-brand-600",
        variant === "dark" && "bg-ink text-white hover:bg-black",
        variant === "secondary" && "border border-line bg-surface text-ink hover:border-cream-300 hover:bg-canvas",
        variant === "ghost" && "text-muted hover:bg-canvas hover:text-ink",
        variant === "danger" && "border border-red-200 bg-white text-red-700 hover:bg-red-50",
        className,
      )}
    />
  );
}

/** The brand mark: a bowl with a wisp of steam turning into a sparkle. */
export function Logo({ className }: { className?: string }) {
  return (
    <span className={cn("inline-flex size-9 shrink-0 items-center justify-center rounded-xl bg-brand-500", className)}>
      <svg viewBox="0 0 32 32" className="size-[70%]" aria-hidden>
        <path d="M5 16h22a11 11 0 0 1-22 0Z" fill="#fff" />
        <path d="M4 16h24" stroke="#fff" strokeWidth="2" strokeLinecap="round" />
        <path d="M13 12c-1.5-1.6 1.5-2.6 0-4.4M18 12c-1.5-1.6 1.5-2.6 0-4.4" stroke="#fff" strokeWidth="1.8" fill="none" strokeLinecap="round" />
        <path d="M24 3.5l.8 1.9 1.9.8-1.9.8-.8 1.9-.8-1.9-1.9-.8 1.9-.8Z" fill="#fff" />
      </svg>
    </span>
  );
}

export function Wordmark() {
  return (
    <span className="flex items-center gap-2.5">
      <Logo />
      <span className="text-xl font-extrabold tracking-tight text-ink">
        Twiggy <span className="text-brand-500">Genie</span>
      </span>
    </span>
  );
}

/** The Indian veg / non-veg symbol: a square with a dot (green veg, brown-red non-veg, amber egg). */
export function VegMark({ type, className }: { type: VegType; className?: string }) {
  const color = type === "veg" ? "border-green-700 bg-green-700" : type === "egg" ? "border-amber-500 bg-amber-500" : "border-red-800 bg-red-800";
  const label = type === "veg" ? "Vegetarian" : type === "egg" ? "Contains egg" : "Non-vegetarian";
  return (
    <span
      role="img"
      aria-label={label}
      title={label}
      className={cn("inline-flex size-3.5 shrink-0 items-center justify-center rounded-[3px] border-[1.5px] bg-white", color.split(" ")[0], className)}
    >
      <span className={cn("size-1.5 rounded-full", color.split(" ")[1])} />
    </span>
  );
}

export function Spice({ level, showNone = true }: { level: number; showNone?: boolean }) {
  if (level <= 0) return showNone ? <span className="text-xs text-muted">Mild</span> : null;
  return (
    <span className="inline-flex items-center" role="img" aria-label={`Spice level ${level} of 5`} title={`Spice ${level}/5`}>
      {Array.from({ length: 5 }, (_, i) => (
        <Flame key={i} aria-hidden className={cn("size-3 -mx-px", i < level ? "fill-red-500 text-red-500" : "text-stone-300")} strokeWidth={2} />
      ))}
    </span>
  );
}

export function Rating({ value, className }: { value: number; className?: string }) {
  return (
    <span
      className={cn(
        "inline-flex items-center gap-0.5 rounded-md px-1.5 py-0.5 text-xs font-bold text-white",
        value >= 4 ? "bg-green-700" : value >= 3.5 ? "bg-green-600" : "bg-amber-600",
        className,
      )}
      aria-label={`Rated ${value.toFixed(1)} out of 5`}
    >
      {value.toFixed(1)} ★
    </span>
  );
}

/**
 * A food picture: a real photo of that kind of dish when there is one, otherwise an emoji on a
 * tinted tile. Sizes: sm/md/lg are square thumbnails; "fill" covers its (relative) parent.
 */
export function FoodTile({
  name,
  cuisine,
  size = "md",
  className,
}: {
  name?: string;
  cuisine?: string;
  size?: "sm" | "md" | "lg" | "fill";
  className?: string;
}) {
  const photo = cuisine ? cuisinePhoto(cuisine) : dishPhoto(name ?? "");
  const box = cn(
    "shrink-0 overflow-hidden",
    size === "sm" && "size-10 rounded-xl text-lg",
    size === "md" && "size-14 rounded-xl text-2xl",
    size === "lg" && "size-20 rounded-2xl text-3xl",
    size === "fill" && "absolute inset-0 text-5xl",
    className,
  );
  if (photo)
    return (
      <span className={cn(size !== "fill" && "relative", "block bg-canvas", box)}>
        <Image src={photo} alt="" fill sizes={size === "fill" ? "(max-width: 640px) 80vw, 320px" : "80px"} className="object-cover" />
      </span>
    );
  const v = cuisine ? cuisineVisual(cuisine) : dishVisual(name ?? "");
  return (
    <span aria-hidden className={cn("inline-flex items-center justify-center", v.tint, box)}>
      {v.emoji}
    </span>
  );
}

export function Spinner({ className }: { className?: string }) {
  return (
    <span
      aria-hidden
      className={cn("inline-block size-3.5 animate-spin rounded-full border-2 border-current border-r-transparent", className)}
    />
  );
}

/** Three bouncing dots: Genie is working. */
export function TypingDots() {
  return (
    <span className="inline-flex items-center gap-1" aria-hidden>
      {[0, 1, 2].map((i) => (
        <span key={i} className="size-1.5 animate-pulse-dot rounded-full bg-brand-500" style={{ animationDelay: `${i * 0.18}s` }} />
      ))}
    </span>
  );
}

export function Pill({
  children,
  tone = "stone",
  className,
}: {
  children: React.ReactNode;
  tone?: "stone" | "red" | "green" | "amber" | "brand" | "white";
  className?: string;
}) {
  const tones = {
    stone: "bg-cream-200 text-ink/80",
    red: "bg-red-50 text-red-700 ring-1 ring-red-100",
    green: "bg-green-50 text-green-800 ring-1 ring-green-100",
    amber: "bg-amber-50 text-amber-800 ring-1 ring-amber-100",
    brand: "bg-brand-50 text-brand-700 ring-1 ring-brand-100",
    white: "bg-white text-ink/80 ring-1 ring-line",
  };
  return (
    <span className={cn("inline-flex items-center gap-1 whitespace-nowrap rounded-full px-2.5 py-0.5 text-xs font-medium", tones[tone], className)}>
      {children}
    </span>
  );
}

export function Notice({ children, tone = "red", onClose }: { children: React.ReactNode; tone?: "red" | "amber"; onClose?: () => void }) {
  const Icon = tone === "red" ? AlertTriangle : Info;
  return (
    <div
      role="alert"
      className={cn(
        "flex items-start gap-2 rounded-xl px-3 py-2.5 text-sm",
        tone === "red" ? "bg-red-50 text-red-800 ring-1 ring-red-100" : "bg-amber-50 text-amber-900 ring-1 ring-amber-100",
      )}
    >
      <Icon className="mt-0.5 size-4 shrink-0" aria-hidden />
      <span className="flex-1">{children}</span>
      {onClose && (
        <button onClick={onClose} className="rounded p-0.5 opacity-60 hover:opacity-100" aria-label="Dismiss">
          <X className="size-4" />
        </button>
      )}
    </div>
  );
}

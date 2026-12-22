"use client";

import { ShieldCheck } from "lucide-react";
import { useEffect, useRef, type ReactNode } from "react";

import { cn } from "@/lib/format";

import { Logo } from "./ui";

/**
 * The start-screen hero: a dark panel with the greeting on the left and a framed, looping food video
 * on the right (Pexels licence; credited on /credits). The frame tilts a little toward the pointer.
 * Under reduced motion the video stays on its poster frame and nothing tilts.
 * `compact` is the slimmer page-header version used on the other pages.
 */
export function HeroBanner({
  title,
  subtitle,
  rules = [],
  compact = false,
}: {
  title: ReactNode;
  subtitle: ReactNode;
  rules?: string[];
  compact?: boolean;
}) {
  const cardRef = useRef<HTMLDivElement>(null);
  const frameRef = useRef<HTMLDivElement>(null);
  const videoRef = useRef<HTMLVideoElement>(null);

  useEffect(() => {
    const card = cardRef.current;
    const frame = frameRef.current;
    const video = videoRef.current;
    if (!card || !frame || !video) return;
    const reduce = window.matchMedia("(prefers-reduced-motion: reduce)");
    if (reduce.matches) return;
    if (frame.getClientRects().length === 0) return; // the frame is hidden (compact banner on a phone): don't fetch the video

    video.play().catch(() => {}); // autoplay can be refused (e.g. data saver): the poster stays
    let raf = 0;
    const move = (e: PointerEvent) => {
      const r = card.getBoundingClientRect();
      const x = (e.clientX - r.left) / r.width - 0.5;
      const y = (e.clientY - r.top) / r.height - 0.5;
      cancelAnimationFrame(raf);
      raf = requestAnimationFrame(() => {
        frame.style.transform = `rotateY(${(-8 + x * 10).toFixed(2)}deg) rotateX(${(y * -8).toFixed(2)}deg)`;
      });
    };
    const leave = () => {
      cancelAnimationFrame(raf);
      frame.style.transform = "";
    };
    card.addEventListener("pointermove", move);
    card.addEventListener("pointerleave", leave);
    return () => {
      cancelAnimationFrame(raf);
      card.removeEventListener("pointermove", move);
      card.removeEventListener("pointerleave", leave);
    };
  }, []);

  return (
    <div
      ref={cardRef}
      className={cn(
        "relative grid overflow-hidden rounded-3xl bg-ink text-white shadow-lift md:items-center",
        compact ? "md:grid-cols-[1.4fr_1fr]" : "md:grid-cols-[1.15fr_1fr]",
      )}
    >
      {/* Soft brand glow behind the text */}
      <div
        className="pointer-events-none absolute -left-24 -top-24 size-72 rounded-full bg-brand-500/25 blur-3xl"
        aria-hidden
      />

      <div className={cn("relative order-2 md:order-1", compact ? "p-5 sm:px-7 sm:py-6" : "p-5 sm:p-8 md:py-10")}>
        <span className={cn("mb-5 hidden", !compact && "md:block")}>
          <Logo className="size-11 rounded-2xl" />
        </span>
        <h1 className={cn("font-extrabold leading-[1.12] tracking-tight", compact ? "text-2xl sm:text-3xl" : "text-[26px] sm:text-4xl")}>{title}</h1>
        <div className={cn("text-white/75", compact ? "mt-2 text-sm" : "mt-3 max-w-sm text-[15px]")}>{subtitle}</div>
        {rules.length > 0 && (
          <p className="mt-5 inline-flex max-w-full items-center gap-1.5 rounded-lg bg-white/10 px-2.5 py-1 text-xs font-medium text-white/90 ring-1 ring-white/10">
            <ShieldCheck className="size-3.5 shrink-0 text-green-300" aria-hidden />
            <span className="truncate">Always respected: {rules.join(" · ")}</span>
          </p>
        )}
      </div>

      <div className={cn("relative order-1 p-3 pb-0 [perspective:900px] md:order-2 md:pl-0", compact ? "hidden sm:block md:p-4" : "md:p-6")}>
        <div
          ref={frameRef}
          className={`relative aspect-video overflow-hidden rounded-2xl shadow-2xl ring-1 ring-white/15 transition-transform duration-300 ease-out ${compact ? "md:aspect-[16/10]" : "md:aspect-square"} md:[transform:rotateY(-8deg)] motion-reduce:transform-none`}
        >
          <video
            ref={videoRef}
            src="/hero-food.mp4"
            poster="/hero-food-poster.jpg"
            muted
            loop
            playsInline
            preload="none"
            aria-hidden
            tabIndex={-1}
            className="absolute inset-0 size-full object-cover"
          />
          <div className="absolute inset-0 bg-linear-to-t from-black/40 via-transparent to-transparent" aria-hidden />
        </div>
      </div>
    </div>
  );
}

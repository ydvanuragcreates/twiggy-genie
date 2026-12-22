"use client";

import { Menu, Plus, ShoppingBag, X } from "lucide-react";
import Image from "next/image";
import Link from "next/link";
import { usePathname } from "next/navigation";
import { useEffect, useState, useSyncExternalStore } from "react";

import { useRequireUser } from "@/lib/auth";
import { useCart } from "@/lib/cart";
import { useConversations } from "@/lib/conversations";
import { cn } from "@/lib/format";

import { CartPanel } from "./CartPanel";
import { NAV, Sidebar } from "./Sidebar";
import { Logo, Spinner } from "./ui";

const COLLAPSE_KEY = "twiggy.sidebar.collapsed";

function useMedia(query: string) {
  return useSyncExternalStore(
    (cb) => {
      const m = window.matchMedia(query);
      m.addEventListener("change", cb);
      return () => m.removeEventListener("change", cb);
    },
    () => window.matchMedia(query).matches,
    () => true,
  );
}

/**
 * The app frame on every signed-in page.
 *  - Desktop (≥1024px): sidebar (collapsible) | page | cart column (when `withCart`).
 *  - Tablet (768–1023px): sidebar collapsed to icons; the cart opens as a drawer.
 *  - Mobile: a top bar, the sidebar as a drawer, a bottom navigation bar and the cart drawer.
 */
export function Shell({ children, withCart = false }: { children: React.ReactNode; withCart?: boolean }) {
  const user = useRequireUser();
  const { cart } = useCart();
  const { select } = useConversations();
  const path = usePathname();
  const desktop = useMedia("(min-width: 1024px)");
  const [navOpen, setNavOpen] = useState(false);
  const [cartOpen, setCartOpen] = useState(false);
  const [collapsedPref, setCollapsedPref] = useState(() => typeof window !== "undefined" && window.localStorage.getItem(COLLAPSE_KEY) === "1");
  const count = cart?.item_count ?? 0;

  // Close drawers when the page changes.
  useEffect(() => {
    setNavOpen(false); // eslint-disable-line react-hooks/set-state-in-effect -- reset on navigation
    setCartOpen(false);
  }, [path]);

  // Escape closes an open drawer.
  useEffect(() => {
    if (!navOpen && !cartOpen) return;
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Escape") {
        setNavOpen(false);
        setCartOpen(false);
      }
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [navOpen, cartOpen]);

  if (!user)
    return (
      <div className="flex h-dvh items-center justify-center text-brand-500">
        <Spinner className="size-6" />
      </div>
    );

  const toggleCollapsed = () => {
    window.localStorage.setItem(COLLAPSE_KEY, collapsedPref ? "0" : "1");
    setCollapsedPref(!collapsedPref);
  };
  const cartColumn = withCart && desktop;
  const cartLabel = count ? `Open cart, ${count} item${count === 1 ? "" : "s"}` : "Open cart";

  const cartBadge = count > 0 && (
    <span className="absolute -right-1.5 -top-1.5 flex h-4.5 min-w-4.5 items-center justify-center rounded-full bg-brand-500 px-1 text-[10px] font-bold text-white ring-2 ring-surface">
      {count}
    </span>
  );

  return (
    <div className="flex h-dvh overflow-hidden bg-canvas">
      {/* Sidebar: static on tablet and desktop, a sliding drawer on mobile. */}
      <div className="relative z-20 hidden md:block">
        <Sidebar collapsed={desktop ? collapsedPref : true} onToggle={desktop ? toggleCollapsed : undefined} />
      </div>
      <div
        className={cn(
          "fixed inset-y-0 left-0 z-40 transition-transform duration-200 md:hidden",
          navOpen ? "translate-x-0 shadow-lift" : "-translate-x-full",
        )}
        inert={!navOpen}
      >
        <Sidebar collapsed={false} onNavigate={() => setNavOpen(false)} />
        <button onClick={() => setNavOpen(false)} className="absolute right-2 top-3.5 rounded-lg p-2 text-muted hover:bg-canvas" aria-label="Close menu">
          <X className="size-5" />
        </button>
      </div>

      <main className="flex min-w-0 flex-1 flex-col">
        {/* Mobile top bar */}
        <header className="flex h-14 shrink-0 items-center justify-between border-b border-line bg-surface px-2 md:hidden">
          <button onClick={() => setNavOpen(true)} className="rounded-lg p-2.5 text-ink hover:bg-canvas" aria-label="Open menu">
            <Menu className="size-5" />
          </button>
          <Link href="/" className="flex items-center gap-2 text-[17px] font-extrabold tracking-tight">
            <Logo className="size-7" />
            <span>
              Twiggy <span className="text-brand-600">Genie</span>
            </span>
          </Link>
          <button
            onClick={() => select(null)}
            className={cn("rounded-lg p-2.5 text-ink hover:bg-canvas", path !== "/" && "invisible")}
            aria-label="New chat"
          >
            <Plus className="size-5" />
          </button>
        </header>
        {/* Tablet: a cart button above the page */}
        <div className="hidden h-12 shrink-0 items-center justify-end border-b border-line bg-surface px-4 md:flex lg:hidden">
          <button onClick={() => setCartOpen(true)} className="flex items-center gap-2 rounded-lg px-3 py-1.5 text-sm font-semibold hover:bg-canvas" aria-label={cartLabel}>
            <span className="relative">
              <ShoppingBag className="size-5" aria-hidden />
              {cartBadge}
            </span>
            Cart
          </button>
        </div>

        <div className="relative isolate flex min-h-0 flex-1 flex-col bg-canvas">
          {/* A static food photo behind every page (Pexels licence; credited on /credits), washed out so content stays readable. */}
          <div className="pointer-events-none absolute inset-0 -z-10 overflow-hidden" aria-hidden>
            <Image src="/home-bg.jpg" alt="" fill priority sizes="100vw" className="object-cover" />
            <div className="absolute inset-0 bg-canvas/82" />
          </div>
          {children}
        </div>

        {/* Mobile bottom navigation */}
        <nav aria-label="Primary" className="grid h-16 shrink-0 grid-cols-5 border-t border-line bg-surface md:hidden">
          <BottomLink href={NAV[0].href} label="Chat" icon={NAV[0].icon} active={path === NAV[0].href} />
          <BottomLink href={NAV[1].href} label="Explore" icon={NAV[1].icon} active={path === NAV[1].href} />
          <button onClick={() => setCartOpen(true)} className="flex flex-col items-center justify-center gap-1 text-[11px] font-semibold text-muted" aria-label={cartLabel}>
            <span className="relative">
              <ShoppingBag className="size-5" aria-hidden />
              {cartBadge}
            </span>
            Cart
          </button>
          <BottomLink href={NAV[2].href} label="Orders" icon={NAV[2].icon} active={path === NAV[2].href} />
          <BottomLink href={NAV[3].href} label="Profile" icon={NAV[3].icon} active={path === NAV[3].href} />
        </nav>
      </main>

      {/* Cart: a column on desktop chat and explore pages, a sliding drawer everywhere else. */}
      {cartColumn ? (
        <div className="flex w-[21rem] shrink-0 xl:w-[23rem]">
          <CartPanel />
        </div>
      ) : (
        <div
          className={cn(
            "fixed inset-y-0 right-0 z-40 flex w-[min(24rem,100vw)] transition-transform duration-200",
            cartOpen ? "translate-x-0 shadow-lift" : "translate-x-full",
          )}
          inert={!cartOpen}
        >
          <CartPanel onClose={() => setCartOpen(false)} />
        </div>
      )}

      {(navOpen || cartOpen) && (
        <div
          className="fixed inset-0 z-30 bg-ink/30"
          onClick={() => {
            setNavOpen(false);
            setCartOpen(false);
          }}
          aria-hidden
        />
      )}
    </div>
  );
}

function BottomLink({ href, label, icon: Icon, active }: { href: string; label: string; icon: React.ComponentType<{ className?: string }>; active: boolean }) {
  return (
    <Link
      href={href}
      aria-current={active ? "page" : undefined}
      className={cn("flex flex-col items-center justify-center gap-1 text-[11px] font-semibold", active ? "text-brand-600" : "text-muted")}
    >
      <Icon className="size-5" aria-hidden />
      {label}
    </Link>
  );
}

"use client";

import {
  Compass,
  LogOut,
  MessageCircle,
  MessageSquareText,
  PanelLeftClose,
  PanelLeftOpen,
  Plug,
  Plus,
  Receipt,
  SlidersHorizontal,
  Trash2,
} from "lucide-react";
import Link from "next/link";
import { usePathname, useRouter } from "next/navigation";
import type { ReactNode } from "react";

import { useAuth } from "@/lib/auth";
import { useConversations } from "@/lib/conversations";
import { cn, initials } from "@/lib/format";
import { DIETS } from "@/lib/types";

import { Logo } from "./ui";

export const NAV = [
  { href: "/", label: "Chat", icon: MessageCircle },
  { href: "/explore", label: "Explore", icon: Compass },
  { href: "/orders", label: "My orders", icon: Receipt },
  { href: "/profile", label: "Preferences", icon: SlidersHorizontal },
  { href: "/connect", label: "Connect AI apps", icon: Plug },
] as const;

/** A label that appears beside an icon in the collapsed rail, on hover or keyboard focus. */
function Tip({ show, label, children }: { show: boolean; label: string; children: ReactNode }) {
  if (!show) return <>{children}</>;
  return (
    <span className="group/tip relative block">
      {children}
      <span
        aria-hidden
        className="pointer-events-none absolute left-full top-1/2 z-50 ml-3 -translate-y-1/2 whitespace-nowrap rounded-lg bg-ink px-2.5 py-1.5 text-xs font-semibold text-white opacity-0 shadow-lift transition-opacity group-focus-within/tip:opacity-100 group-hover/tip:opacity-100"
      >
        {label}
      </span>
    </span>
  );
}

/**
 * Navigation and chat history, on every page. Desktop: expanded (labels and recent chats) or
 * collapsed to an icon rail with hover labels. Mobile: always expanded, inside a drawer.
 */
export function Sidebar({
  collapsed,
  onToggle,
  onNavigate,
}: {
  collapsed: boolean;
  onToggle?: () => void;
  onNavigate?: () => void;
}) {
  const { user, logout } = useAuth();
  const { conversations, activeId, select, remove } = useConversations();
  const path = usePathname();
  const router = useRouter();
  const diet = DIETS.find((d) => d.value === user?.profile.diet)?.label;

  const open = (id: string | null) => {
    select(id);
    onNavigate?.();
    if (path !== "/") router.push("/");
  };

  const iconBtn = "flex size-9 items-center justify-center rounded-lg text-muted transition hover:bg-canvas hover:text-ink";

  return (
    <nav
      aria-label="Main"
      className={cn("flex h-full flex-col border-r border-line bg-surface transition-[width] duration-200", collapsed ? "w-[76px]" : "w-[264px]")}
    >
      {/* Brand */}
      <div className={cn("flex shrink-0 items-center", collapsed ? "flex-col gap-2 pb-1 pt-4" : "h-16 justify-between pl-5 pr-3")}>
        <Link href="/" className="flex items-center gap-2.5" aria-label="Twiggy Genie home" onClick={onNavigate}>
          <Logo className="size-9" />
          {!collapsed && (
            <span className="text-[17px] font-extrabold tracking-tight">
              Twiggy <span className="text-brand-600">Genie</span>
            </span>
          )}
        </Link>
        {onToggle && (
          <Tip show={collapsed} label="Expand sidebar">
            <button
              onClick={onToggle}
              className={iconBtn}
              aria-label={collapsed ? "Expand sidebar" : "Collapse sidebar"}
              title={collapsed ? undefined : "Collapse sidebar"}
            >
              {collapsed ? <PanelLeftOpen className="size-4.5" /> : <PanelLeftClose className="size-4.5" />}
            </button>
          </Tip>
        )}
      </div>

      {/* New chat */}
      <div className={cn("shrink-0", collapsed ? "flex justify-center pt-2" : "px-4 pt-1")}>
        <Tip show={collapsed} label="New chat">
          <button
            onClick={() => open(null)}
            className={cn(
              "flex items-center justify-center gap-2 rounded-xl bg-brand-500 text-sm font-bold text-white shadow-[0_6px_16px_-6px_rgb(255_106_19/0.6)] transition hover:bg-brand-600 active:scale-[0.98]",
              collapsed ? "size-11" : "h-11 w-full",
            )}
            aria-label="New chat"
          >
            <Plus className="size-4.5" strokeWidth={2.5} aria-hidden />
            {!collapsed && "New chat"}
          </button>
        </Tip>
      </div>

      {/* Navigation */}
      <ul className={cn("mt-5 shrink-0 space-y-1", collapsed ? "flex flex-col items-center" : "px-3")}>
        {NAV.map(({ href, label, icon: Icon }) => {
          const active = path === href;
          return (
            <li key={href}>
              <Tip show={collapsed} label={label}>
                <Link
                  href={href}
                  onClick={onNavigate}
                  aria-current={active ? "page" : undefined}
                  className={cn(
                    "relative flex items-center gap-3 rounded-xl text-sm font-medium transition-colors",
                    collapsed ? "size-11 justify-center" : "h-10 px-3",
                    active ? "bg-brand-50 font-semibold text-brand-700" : "text-ink/75 hover:bg-canvas hover:text-ink",
                  )}
                >
                  {active && (
                    <span
                      className={cn("absolute top-1/2 h-5 w-1 -translate-y-1/2 rounded-full bg-brand-500", collapsed ? "-left-4" : "-left-3")}
                      aria-hidden
                    />
                  )}
                  <Icon className="size-[18px] shrink-0" aria-hidden />
                  {collapsed ? <span className="sr-only">{label}</span> : label}
                </Link>
              </Tip>
            </li>
          );
        })}
      </ul>

      {/* Recent chats (expanded only) */}
      {!collapsed ? (
        <div className="mt-6 flex min-h-0 flex-1 flex-col">
          <h2 className="px-6 pb-2 text-[11px] font-bold uppercase tracking-wider text-muted/80">Recent chats</h2>
          <div className="min-h-0 flex-1 overflow-y-auto px-3 pb-3">
            {conversations === null ? (
              <div className="space-y-3 px-3 pt-1" aria-label="Loading chats">
                {[70, 55, 80].map((w) => (
                  <div key={w} className="skeleton h-3.5 rounded" style={{ width: `${w}%` }} />
                ))}
              </div>
            ) : conversations.length === 0 ? (
              <div className="mx-1 rounded-xl border border-dashed border-line px-3 py-4 text-center">
                <MessageSquareText className="mx-auto size-5 text-muted/70" aria-hidden />
                <p className="mt-1.5 text-xs leading-relaxed text-muted">No chats yet. Your conversations with Genie will appear here.</p>
              </div>
            ) : (
              <ul className="space-y-0.5">
                {conversations.map((c) => {
                  const active = c.id === activeId && path === "/";
                  return (
                    <li key={c.id} className="group relative">
                      <button
                        onClick={() => open(c.id)}
                        aria-current={active ? "true" : undefined}
                        title={c.title}
                        className={cn(
                          "flex w-full items-center gap-2.5 rounded-lg px-3 py-2 pr-8 text-left text-[13px] transition-colors",
                          active ? "bg-canvas font-semibold text-ink" : "text-ink/70 hover:bg-canvas hover:text-ink",
                        )}
                      >
                        <MessageSquareText className={cn("size-3.5 shrink-0", active ? "text-brand-500" : "text-muted/70")} aria-hidden />
                        <span className="truncate">{c.title}</span>
                      </button>
                      <button
                        onClick={() => window.confirm("Delete this conversation?") && remove(c.id)}
                        className="absolute right-1.5 top-1/2 hidden -translate-y-1/2 rounded-md p-1 text-muted hover:bg-surface hover:text-red-600 group-focus-within:block group-hover:block"
                        aria-label={`Delete conversation ${c.title}`}
                      >
                        <Trash2 className="size-3.5" />
                      </button>
                    </li>
                  );
                })}
              </ul>
            )}
          </div>
        </div>
      ) : (
        <div className="flex-1" />
      )}

      {/* Account */}
      <div className={cn("shrink-0 border-t border-line", collapsed ? "flex flex-col items-center gap-1 py-3" : "p-3")}>
        {collapsed ? (
          <>
            <Tip show label={user?.profile.full_name || user?.email || "Your account"}>
              <Link
                href="/profile"
                onClick={onNavigate}
                className="flex size-10 items-center justify-center rounded-full bg-brand-100 text-xs font-bold text-brand-700 transition hover:ring-2 hover:ring-brand-200"
                aria-label={`Profile of ${user?.email}`}
              >
                {initials(user?.profile.full_name, user?.email)}
              </Link>
            </Tip>
            <Tip show label="Sign out">
              <button onClick={logout} className={iconBtn} aria-label="Sign out">
                <LogOut className="size-4" />
              </button>
            </Tip>
          </>
        ) : (
          <div className="flex items-center gap-2.5 rounded-xl bg-canvas p-2">
            <Link
              href="/profile"
              onClick={onNavigate}
              className="flex size-9 shrink-0 items-center justify-center rounded-full bg-brand-100 text-xs font-bold text-brand-700"
              title={user?.email}
              aria-label={`Profile of ${user?.email}`}
            >
              {initials(user?.profile.full_name, user?.email)}
            </Link>
            <span className="min-w-0 flex-1 leading-tight">
              <span className="block truncate text-sm font-semibold">{user?.profile.full_name || "Your account"}</span>
              <span className="block truncate text-xs text-muted">{[diet, user?.profile.city].filter(Boolean).join(" · ") || user?.email}</span>
            </span>
            <button onClick={logout} className={cn(iconBtn, "hover:bg-surface")} aria-label="Sign out" title="Sign out">
              <LogOut className="size-4" />
            </button>
          </div>
        )}
      </div>
    </nav>
  );
}

"use client";

import { ArrowDown, ArrowUp, MapPin, Mic, ShieldCheck, Square, Volume2, VolumeX, Wallet, WifiOff } from "lucide-react";
import Image from "next/image";
import Link from "next/link";
import { useCallback, useEffect, useRef, useState, useSyncExternalStore } from "react";

import { api, ApiError, streamChat } from "@/lib/api";
import { useAuth } from "@/lib/auth";
import { useCart } from "@/lib/cart";
import { allergenLabel, cn, rupees, timeOfDaySuggestions, type Suggestion } from "@/lib/format";
import { CATEGORIES, categoryPhoto } from "@/lib/photos";
import { canListen, canSpeak, createRecognizer, speak, stopSpeaking, type Recognizer } from "@/lib/speech";
import { DIETS, type Cart, type ChatEvent, type OrderPreview, type Profile, type TranscriptEntry } from "@/lib/types";

import { RichText } from "./RichText";
import { collectNames, StepList, ToolResultView, type ToolItem } from "./ToolActivity";
import { Logo, Notice, TypingDots } from "./ui";
import { HeroBanner } from "./HeroBanner";
import { UsualOrders } from "./UsualOrders";

type Item =
  | { kind: "user"; key: string; text: string }
  | { kind: "assistant"; key: string; text: string }
  | { kind: "tool"; key: string; tool: ToolItem }
  | { kind: "error"; key: string; text: string };

/** What the message list renders: consecutive tool calls are grouped into one block of steps. */
type Block = Exclude<Item, { kind: "tool" }> | { kind: "tools"; key: string; tools: ToolItem[] };

/** Example prompts: each one is sent to Genie as a real message. */
const PROMPTS: Suggestion[] = [
  { emoji: "🌶️", title: "Spicy", text: "Something spicy under ₹300" },
  { emoji: "🥗", title: "Veg", text: "Find vegetarian food near me" },
  { emoji: "⚡", title: "Quick", text: "Something quick, under 20 minutes" },
  { emoji: "🌿", title: "Jain", text: "Show me Jain-friendly restaurants" },
  { emoji: "🥜", title: "No peanuts", text: "Something delicious without peanuts" },
];
const SPEAK_KEY = "twiggy.speak";

let seq = 0;
const key = () => `k${++seq}`;

function fromTranscript(entries: TranscriptEntry[]): Item[] {
  const items: Item[] = [];
  const tools = new Map<string, ToolItem>();
  for (const e of entries) {
    if (e.role === "user") items.push({ kind: "user", key: key(), text: e.content });
    else if (e.role === "assistant") items.push({ kind: "assistant", key: key(), text: e.content });
    else if (e.role === "tool_call") {
      const tool: ToolItem = { id: e.id, name: e.name, args: e.args };
      tools.set(e.id, tool);
      items.push({ kind: "tool", key: key(), tool });
    } else if (e.role === "tool_result") {
      const tool = tools.get(e.id);
      if (tool) tool.result = { ok: e.ok, data: e.data, error: e.error };
    }
  }
  return items;
}

function toBlocks(items: Item[]): Block[] {
  const blocks: Block[] = [];
  for (const it of items) {
    const last = blocks[blocks.length - 1];
    if (it.kind === "tool") {
      if (last?.kind === "tools") last.tools.push(it.tool);
      else blocks.push({ kind: "tools", key: it.key, tools: [it.tool] });
    } else blocks.push(it);
  }
  return blocks;
}

export function Chat({
  conversationId,
  onConversationCreated,
  onTurnFinished,
}: {
  conversationId: string | null;
  onConversationCreated: (id: string) => void;
  onTurnFinished: () => void;
}) {
  const { user } = useAuth();
  const { setCart, refresh, refreshOrders } = useCart();
  const [items, setItems] = useState<Item[]>([]);
  const [input, setInput] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [createdId, setCreatedId] = useState<string | null>(null); // a conversation this instance started
  const [loadedId, setLoadedId] = useState<string | null>(null);
  const abortRef = useRef<AbortController | null>(null);
  const scrollRef = useRef<HTMLDivElement>(null);
  const inputRef = useRef<HTMLTextAreaElement>(null);
  // Voice: speech-to-text into the message box, and optional read-aloud of Genie's replies.
  const [listening, setListening] = useState(false);
  const [speakOn, setSpeakOn] = useState(() => typeof window !== "undefined" && window.localStorage.getItem(SPEAK_KEY) === "1");
  const [voice] = useState(() => ({ listen: canListen(), speak: canSpeak() }));
  const recognizerRef = useRef<Recognizer | null>(null);
  const replyRef = useRef(""); // the text of the reply being streamed, for read-aloud
  const sendRef = useRef<(text: string) => void>(() => {});

  // The parent remounts Chat when the user switches conversation, so this loads once per
  // conversation. A conversation we just created has nothing to load: its reply is streaming.
  useEffect(() => {
    if (!conversationId || conversationId === createdId) return;
    let live = true;
    api
      .conversation(conversationId)
      .then((c) => live && setItems(fromTranscript(c.messages)))
      .catch((e) => live && setError(e instanceof ApiError ? e.message : "Could not load the conversation"))
      .finally(() => live && setLoadedId(conversationId));
    return () => {
      live = false;
    };
  }, [conversationId, createdId]);

  useEffect(
    () => () => {
      abortRef.current?.abort(); // leaving: stop any reply still streaming
      recognizerRef.current?.stop();
      stopSpeaking();
    },
    [],
  );
  const loading = conversationId !== null && conversationId !== createdId && loadedId !== conversationId;

  // Follow new messages only while the user is at the bottom; otherwise offer a jump button.
  const stickRef = useRef(true);
  const [atBottom, setAtBottom] = useState(true);
  const onScroll = () => {
    const el = scrollRef.current;
    if (!el) return;
    const near = el.scrollHeight - el.scrollTop - el.clientHeight < 120;
    stickRef.current = near;
    setAtBottom(near);
  };
  const jumpToLatest = () => {
    stickRef.current = true;
    scrollRef.current?.scrollTo({ top: scrollRef.current.scrollHeight, behavior: "smooth" });
  };
  useEffect(() => {
    const el = scrollRef.current;
    if (el && stickRef.current && items.length > 0) el.scrollTop = el.scrollHeight; // the start screen stays at the top
  }, [items, busy]);

  // Network status: say so instead of failing silently.
  const online = useSyncExternalStore(
    (cb) => {
      window.addEventListener("online", cb);
      window.addEventListener("offline", cb);
      return () => {
        window.removeEventListener("online", cb);
        window.removeEventListener("offline", cb);
      };
    },
    () => navigator.onLine,
    () => true,
  );

  // The message box grows with its text, up to a limit.
  useEffect(() => {
    const el = inputRef.current;
    if (!el) return;
    el.style.height = "auto";
    el.style.height = `${Math.min(el.scrollHeight, 160)}px`;
  }, [input]);

  const onEvent = useCallback(
    (ev: ChatEvent) => {
      if (ev.type === "token") {
        replyRef.current += ev.text;
        setItems((prev) => {
          const last = prev[prev.length - 1];
          if (last?.kind === "assistant") return [...prev.slice(0, -1), { ...last, text: last.text + ev.text }];
          return [...prev, { kind: "assistant", key: key(), text: ev.text }];
        });
      } else if (ev.type === "tool_call") {
        setItems((prev) => [...prev, { kind: "tool", key: key(), tool: { id: ev.id, name: ev.name, args: ev.args } }]);
      } else if (ev.type === "tool_result") {
        setItems((prev) =>
          prev.map((it) =>
            it.kind === "tool" && it.tool.id === ev.id
              ? { ...it, tool: { ...it.tool, result: { ok: ev.ok, data: ev.data, error: ev.error } } }
              : it,
          ),
        );
        // Keep the cart panel in step with what Genie did.
        if (ev.ok && (ev.name === "add_to_cart" || ev.name === "view_cart")) setCart(ev.data as Cart);
        else if (ev.ok && ev.name === "preview_order") setCart((ev.data as OrderPreview).cart);
        else if (ev.name === "place_order" || ev.name === "cancel_order") {
          refresh();
          refreshOrders();
        }
      } else if (ev.type === "error") {
        setItems((prev) => [...prev, { kind: "error", key: key(), text: ev.message }]);
      }
    },
    [setCart, refresh, refreshOrders],
  );

  async function send(text: string) {
    const content = text.trim();
    if (!content || busy) return;
    setError(null);
    setBusy(true);
    setInput("");
    setItems((prev) => [...prev, { kind: "user", key: key(), text: content }]);
    stickRef.current = true; // sending jumps to the newest message
    replyRef.current = "";
    stopSpeaking();
    const controller = new AbortController();
    abortRef.current = controller;
    try {
      let id = conversationId;
      if (!id) {
        id = (await api.newConversation()).id;
        setCreatedId(id);
        onConversationCreated(id);
      }
      await streamChat(id, content, onEvent, controller.signal);
    } catch (e) {
      const msg = e instanceof ApiError ? e.message : "Genie didn't respond. Please try again.";
      setItems((prev) => [...prev, { kind: "error", key: key(), text: msg }]);
    } finally {
      setBusy(false);
      abortRef.current = null;
      onTurnFinished();
      if (speakOn && !controller.signal.aborted) speak(replyRef.current);
    }
  }
  useEffect(() => {
    sendRef.current = send; // voice input sends when speech ends, with the latest state
  });

  function toggleListening() {
    if (listening) {
      recognizerRef.current?.stop();
      return;
    }
    stopSpeaking();
    const rec = createRecognizer({
      onText: setInput,
      onDone: (text) => {
        setListening(false);
        recognizerRef.current = null;
        if (text) sendRef.current(text); // speaking is sending: the order still needs a confirmed preview
      },
      onError: (message) => setError(message),
    });
    if (!rec) return;
    recognizerRef.current = rec;
    setError(null);
    setListening(true);
    rec.start();
  }

  function toggleSpeak() {
    const next = !speakOn;
    setSpeakOn(next);
    window.localStorage.setItem(SPEAK_KEY, next ? "1" : "0");
    if (!next) stopSpeaking();
  }

  // Only the newest preview can be confirmed (the server revokes older ones).
  const latestPreviewId = (() => {
    for (let i = items.length - 1; i >= 0; i--) {
      const it = items[i];
      if (it.kind === "tool" && it.tool.name === "preview_order" && it.tool.result?.ok)
        return (it.tool.result.data as OrderPreview).confirmation_id;
    }
    return null;
  })();
  const lastKind = items[items.length - 1]?.kind;
  const blocks = toBlocks(items);
  const names = collectNames(items.flatMap((it) => (it.kind === "tool" ? [it.tool] : [])));
  const empty = !loading && items.length === 0;

  return (
    <section className="relative flex min-h-0 flex-1 flex-col" aria-label="Chat with Genie">
      {user && !empty && <RulesBar profile={user.profile} />}
      {!online && (
        <p className="flex items-center justify-center gap-2 bg-amber-50 px-4 py-2 text-sm font-medium text-amber-900" role="status">
          <WifiOff className="size-4" aria-hidden /> You&apos;re offline. Genie will be back when your connection is.
        </p>
      )}

      <div ref={scrollRef} onScroll={onScroll} className="relative min-h-0 flex-1 overflow-y-auto">
        <div className="mx-auto flex max-w-3xl flex-col gap-6 px-4 py-8 sm:px-6">
          {loading && (
            <div className="space-y-4" aria-label="Loading conversation">
              <div className="skeleton ml-auto h-10 w-2/5 rounded-2xl" />
              <div className="skeleton h-4 w-3/4 rounded" />
              <div className="skeleton h-4 w-1/2 rounded" />
              <div className="skeleton h-40 w-full rounded-2xl" />
            </div>
          )}
          {empty && <EmptyState profile={user?.profile} onPick={send} />}
          {blocks.map((b) => {
            if (b.kind === "user")
              return (
                <div key={b.key} className="max-w-[80%] animate-rise self-end whitespace-pre-wrap rounded-2xl rounded-br-md border border-line bg-surface px-4 py-2.5 text-[15px] text-ink shadow-card">
                  {b.text}
                </div>
              );
            if (b.kind === "assistant")
              return (
                <div key={b.key} className="flex gap-3">
                  <Logo className="mt-0.5 size-7 rounded-lg" />
                  <div className="min-w-0 flex-1 pt-0.5 text-[15px] leading-relaxed text-ink">
                    <RichText text={b.text} />
                  </div>
                </div>
              );
            if (b.kind === "error")
              return (
                <div key={b.key} className="sm:ml-10">
                  <Notice>{b.text}</Notice>
                </div>
              );
            return (
              <div key={b.key} className="flex animate-rise flex-col gap-3 sm:ml-10">
                <StepList items={b.tools} names={names} />
                {b.tools.map((t) => (
                  <ToolResultView key={t.id} item={t} latestPreviewId={latestPreviewId} onQuickReply={send} busy={busy} />
                ))}
              </div>
            );
          })}
          {busy && lastKind === "user" && (
            <div className="flex items-center gap-3" aria-live="polite">
              <Logo className="size-7 rounded-lg" />
              <span className="inline-flex items-center gap-2 text-sm text-muted">
                <TypingDots /> Genie is thinking…
              </span>
            </div>
          )}
        </div>
      </div>

      {!atBottom && !empty && (
        <button
          onClick={jumpToLatest}
          className="absolute bottom-32 left-1/2 z-10 inline-flex -translate-x-1/2 items-center gap-1.5 rounded-full bg-surface px-3.5 py-1.5 text-xs font-semibold text-ink shadow-lift ring-1 ring-line hover:bg-canvas"
        >
          <ArrowDown className="size-3.5" aria-hidden /> Jump to latest
        </button>
      )}

      <div className="relative px-3 pb-3 pt-1 sm:px-6">
        {error && (
          <div className="mx-auto mb-2 max-w-3xl">
            <Notice onClose={() => setError(null)}>{error}</Notice>
          </div>
        )}
        <form
          className="mx-auto flex max-w-3xl items-end gap-1.5 rounded-2xl border border-line bg-surface p-2 pl-4 shadow-card transition focus-within:border-brand-300 focus-within:ring-4 focus-within:ring-brand-500/10"
          onSubmit={(e) => {
            e.preventDefault();
            send(input);
          }}
        >
          <label htmlFor="chat-input" className="sr-only">
            Message Genie
          </label>
          <textarea
            id="chat-input"
            ref={inputRef}
            value={input}
            onChange={(e) => setInput(e.target.value)}
            onKeyDown={(e) => {
              if (e.key === "Enter" && !e.shiftKey) {
                e.preventDefault();
                send(input);
              }
            }}
            rows={1}
            maxLength={2000}
            placeholder={listening ? "Listening… say what you'd like" : busy ? "Genie is replying…" : "Tell Genie what you're craving…"}
            className="max-h-40 min-h-10 flex-1 resize-none bg-transparent py-2 text-[15px] text-ink placeholder:text-muted/70 focus:outline-none"
          />
          {voice.speak && (
            <button
              type="button"
              onClick={toggleSpeak}
              aria-pressed={speakOn}
              aria-label="Read Genie's replies aloud"
              title={speakOn ? "Reading replies aloud: on" : "Read replies aloud"}
              className={cn("flex size-10 shrink-0 items-center justify-center rounded-xl transition", speakOn ? "bg-brand-50 text-brand-600" : "text-muted hover:bg-canvas hover:text-ink")}
            >
              {speakOn ? <Volume2 className="size-5" /> : <VolumeX className="size-5" />}
            </button>
          )}
          {voice.listen && !busy && (
            <button
              type="button"
              onClick={toggleListening}
              aria-pressed={listening}
              aria-label={listening ? "Stop listening" : "Speak your order"}
              title={listening ? "Stop listening" : "Speak your order"}
              className={cn("relative flex size-10 shrink-0 items-center justify-center rounded-xl transition", listening ? "bg-red-500 text-white" : "text-muted hover:bg-canvas hover:text-ink")}
            >
              {listening && <span className="absolute inset-0 animate-ping rounded-xl bg-red-400 opacity-40" aria-hidden />}
              <Mic className="relative size-5" />
            </button>
          )}
          {busy ? (
            <button
              type="button"
              onClick={() => abortRef.current?.abort()}
              aria-label="Stop"
              title="Stop generating"
              className="flex size-10 shrink-0 items-center justify-center rounded-xl bg-ink text-white hover:bg-black"
            >
              <Square className="size-3.5 fill-current" />
            </button>
          ) : (
            <button
              type="submit"
              disabled={!input.trim() || !online}
              aria-label="Send"
              title="Send"
              className="flex size-10 shrink-0 items-center justify-center rounded-xl bg-brand-500 text-white transition hover:bg-brand-600 active:scale-95 disabled:bg-cream-200 disabled:text-muted/60"
            >
              <ArrowUp className="size-5" strokeWidth={2.5} />
            </button>
          )}
        </form>
        <p className={cn("mx-auto mt-2 flex max-w-3xl items-center justify-center gap-1 text-center text-[11px]", "text-muted")}>
          <ShieldCheck className="size-3" aria-hidden /> Nothing is ordered until you confirm.
          <span aria-hidden className="hidden sm:inline">
            ·
          </span>
          <Link href="/credits" className="hidden underline-offset-2 hover:underline sm:inline">
            Photo credits
          </Link>
        </p>
      </div>
    </section>
  );
}

/** The rules Genie is working under, always in view: they come from the profile and are enforced by the server. */
function RulesBar({ profile }: { profile: Profile }) {
  const diet = DIETS.find((d) => d.value === profile.diet)?.label;
  return (
    <div className="border-b border-line bg-surface">
      <div className="no-scrollbar mx-auto flex max-w-3xl items-center gap-1.5 overflow-x-auto px-4 py-2 text-xs sm:px-6">
        <span className="mr-1 inline-flex shrink-0 items-center gap-1 font-medium text-muted">
          <ShieldCheck className="size-3.5 text-success" aria-hidden /> Your rules
        </span>
        <RuleChips profile={profile} diet={diet} />
        <Link href="/profile" className="ml-auto shrink-0 pl-2 font-semibold text-brand-600 hover:underline">
          Edit
        </Link>
      </div>
    </div>
  );
}

function RuleChips({ profile, diet }: { profile: Profile; diet?: string }) {
  const chip = "inline-flex shrink-0 items-center gap-1 rounded-md px-2 py-0.5 font-medium";
  return (
    <>
      <span className={cn(chip, diet ? "bg-green-50 text-green-800" : "bg-cream-200 text-muted")}>{diet ?? "Diet not set"}</span>
      {profile.allergens.map((a) => (
        <span key={a} className={cn(chip, "bg-red-50 text-red-700")}>
          No {allergenLabel(a)}
        </span>
      ))}
      {profile.city && (
        <span className={cn(chip, "bg-cream-200 text-ink/80")}>
          <MapPin className="size-3" aria-hidden /> {profile.city}
        </span>
      )}
      {profile.default_budget != null && (
        <span className={cn(chip, "bg-cream-200 text-ink/80")}>
          <Wallet className="size-3" aria-hidden /> Usually {rupees(profile.default_budget)}
        </span>
      )}
    </>
  );
}

function EmptyState({ profile, onPick }: { profile?: Profile; onPick: (text: string) => void }) {
  const first = profile?.full_name?.trim().split(" ")[0];
  const diet = DIETS.find((d) => d.value === profile?.diet)?.label;
  const [ideas] = useState(() => timeOfDaySuggestions());
  const timely = ideas.items[0];
  const rules = profile ? [diet, ...profile.allergens.map((a) => `No ${allergenLabel(a)}`), profile.city].filter(Boolean) : [];
  return (
    <div className="flex flex-col gap-8 pb-4 pt-2">
      <HeroBanner
        title={<>Hey{first ? ` ${first}` : ""}! What are you craving today?</>}
        subtitle={<>Tell me what you want, and I&apos;ll find something you&apos;ll love.</>}
        rules={rules as string[]}
      />
      <div className="flex flex-wrap gap-2">
        {[...PROMPTS, ...(timely ? [timely] : [])].map((s) => (
          <button
            key={s.text}
            onClick={() => onPick(s.text)}
            className="inline-flex items-center gap-2 rounded-xl border border-line bg-surface px-3.5 py-2 text-sm font-medium text-ink shadow-card transition hover:-translate-y-px hover:border-brand-300 hover:text-brand-700"
          >
            <span aria-hidden>{s.emoji}</span>
            {s.text}
          </button>
        ))}
      </div>

      <section aria-labelledby="mind-title">
        <h2 id="mind-title" className="mb-3 text-base font-bold text-ink">
          What&apos;s on your mind?
        </h2>
        <div className="no-scrollbar -mx-4 flex gap-3 overflow-x-auto px-4 pb-1 sm:-mx-6 sm:px-6">
          {CATEGORIES.map((c) => {
            const src = categoryPhoto(c.photo);
            return (
              <button key={c.label} onClick={() => onPick(c.ask)} className="group flex w-20 shrink-0 flex-col items-center gap-2" title={c.ask}>
                <span className="relative block size-20 overflow-hidden rounded-full bg-cream-200 ring-2 ring-line transition group-hover:ring-brand-400">
                  {src && <Image src={src} alt="" fill sizes="80px" className="object-cover transition duration-300 group-hover:scale-105" />}
                </span>
                <span className="text-[13px] font-medium text-ink/80 group-hover:text-ink">{c.label}</span>
              </button>
            );
          })}
        </div>
      </section>

      <UsualOrders onAsk={onPick} />
    </div>
  );
}

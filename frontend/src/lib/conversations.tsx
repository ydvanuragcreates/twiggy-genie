"use client";

import { createContext, useCallback, useContext, useEffect, useMemo, useState } from "react";

import { api } from "./api";
import { useAuth } from "./auth";
import type { Conversation } from "./types";

const ACTIVE_KEY = "twiggy.conversation";

/**
 * The user's chats, shared by the sidebar (on every page) and the chat screen. `chatKey` changes
 * whenever the user switches chat, so the chat remounts: it loads that transcript and cancels any
 * reply still streaming for the old one.
 */
interface ConversationsState {
  conversations: Conversation[] | null; // null while loading
  activeId: string | null;
  chatKey: number;
  /** Open a chat (or a new, empty one with null). */
  select: (id: string | null) => void;
  /** Mark a chat active without remounting (the chat just created it and is still streaming). */
  remember: (id: string | null) => void;
  remove: (id: string) => Promise<void>;
  reload: () => Promise<void>;
}

const Ctx = createContext<ConversationsState | null>(null);

export function ConversationsProvider({ children }: { children: React.ReactNode }) {
  const { user } = useAuth();
  const [conversations, setConversations] = useState<Conversation[] | null>(null);
  const [activeId, setActiveId] = useState<string | null>(null);
  const [chatKey, setChatKey] = useState(0);

  const reload = useCallback(async () => {
    try {
      setConversations(await api.conversations());
    } catch {
      setConversations((c) => c ?? []);
    }
  }, []);

  useEffect(() => {
    if (!user) return;
    setActiveId(window.localStorage.getItem(ACTIVE_KEY)); // eslint-disable-line react-hooks/set-state-in-effect -- read once per user from storage
    api
      .conversations()
      .then(setConversations)
      .catch(() => setConversations([]));
  }, [user]);

  const remember = useCallback((id: string | null) => {
    setActiveId(id);
    if (id) window.localStorage.setItem(ACTIVE_KEY, id);
    else window.localStorage.removeItem(ACTIVE_KEY);
  }, []);

  const select = useCallback(
    (id: string | null) => {
      remember(id);
      setChatKey((k) => k + 1);
    },
    [remember],
  );

  const remove = useCallback(
    async (id: string) => {
      await api.deleteConversation(id).catch(() => {});
      if (id === activeId) select(null);
      await reload();
    },
    [activeId, select, reload],
  );

  const value = useMemo(
    () => ({ conversations, activeId, chatKey, select, remember, remove, reload }),
    [conversations, activeId, chatKey, select, remember, remove, reload],
  );
  return <Ctx.Provider value={value}>{children}</Ctx.Provider>;
}

export function useConversations(): ConversationsState {
  const v = useContext(Ctx);
  if (!v) throw new Error("useConversations must be used inside ConversationsProvider");
  return v;
}

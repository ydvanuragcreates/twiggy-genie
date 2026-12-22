"use client";

import { Chat } from "@/components/Chat";
import { Shell } from "@/components/Shell";
import { useConversations } from "@/lib/conversations";

export default function Home() {
  const { activeId, chatKey, remember, reload } = useConversations();
  return (
    <Shell withCart>
      <Chat
        key={chatKey}
        conversationId={activeId}
        onConversationCreated={(id) => {
          remember(id); // same Chat instance: its reply is still streaming
          reload();
        }}
        onTurnFinished={reload}
      />
    </Shell>
  );
}

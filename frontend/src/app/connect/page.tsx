"use client";

import { useState, useSyncExternalStore } from "react";

import { HeroBanner } from "@/components/HeroBanner";
import { Shell } from "@/components/Shell";
import { Button } from "@/components/ui";
import { API_URL, getToken } from "@/lib/api";

/** How to use the same Twiggy tools from Claude Desktop, Cursor or Claude Code (docs/MCP_CLIENTS.md). */
export default function ConnectPage() {
  const token = useSyncExternalStore(
    () => () => {},
    () => getToken() ?? "",
    () => "",
  );
  const [shown, setShown] = useState(false);

  const mcpUrl = `${API_URL}/mcp`;
  const tok = shown ? token : "<your token>";
  const claudeDesktop = JSON.stringify(
    {
      mcpServers: {
        twiggy: {
          command: "npx",
          args: ["-y", "mcp-remote", mcpUrl, "--transport", "http-only", "--header", "Authorization:${TWIGGY_AUTH}"],
          env: { TWIGGY_AUTH: `Bearer ${tok}` },
        },
      },
    },
    null,
    2,
  );
  const cursor = JSON.stringify({ mcpServers: { twiggy: { url: mcpUrl, headers: { Authorization: `Bearer ${tok}` } } } }, null, 2);
  const claudeCode = `claude mcp add --transport http twiggy ${mcpUrl} \\\n  --header "Authorization: Bearer ${tok}"`;

  return (
    <Shell>
      <div className="min-h-0 flex-1 overflow-y-auto">
        <div className="mx-auto max-w-2xl space-y-6 px-4 py-8">
          <HeroBanner compact title="Use Twiggy in your AI assistant" subtitle="Any MCP client gets the same 8 tools as Genie, under the same rules." />

          <section className="space-y-3 rounded-2xl bg-white p-6 shadow-sm ring-1 ring-line">
            <h2 className="font-semibold text-ink">1. Your connection details</h2>
            <p className="text-sm text-muted">
              MCP endpoint (Streamable HTTP): <code className="rounded bg-stone-100 px-1.5 py-0.5 text-[13px]">{mcpUrl}</code>
            </p>
            <p className="text-sm text-muted">Your token acts as you: keep it private. It lasts 24 hours.</p>
            <div className="flex flex-wrap gap-2">
              <Button size="sm" variant="secondary" onClick={() => setShown(!shown)}>
                {shown ? "Hide token in snippets" : "Show token in snippets"}
              </Button>
              <Button size="sm" variant="secondary" onClick={() => navigator.clipboard.writeText(token)} disabled={!token}>
                Copy token
              </Button>
            </div>
          </section>

          <Snippet title="2a. Claude Desktop (claude_desktop_config.json)" code={claudeDesktop} />
          <Snippet title="2b. Cursor (~/.cursor/mcp.json)" code={cursor} />
          <Snippet title="2c. Claude Code" code={claudeCode} />
          <p className="text-xs text-muted">Twiggy refuses any order without a valid, confirmed preview.</p>
        </div>
      </div>
    </Shell>
  );
}

function Snippet({ title, code }: { title: string; code: string }) {
  return (
    <section className="space-y-2">
      <div className="flex items-center justify-between">
        <h2 className="font-semibold text-ink">{title}</h2>
        <Button size="sm" variant="ghost" onClick={() => navigator.clipboard.writeText(code)}>
          Copy
        </Button>
      </div>
      <pre className="overflow-x-auto rounded-2xl bg-ink p-4 font-mono text-xs leading-relaxed text-stone-100">{code}</pre>
    </section>
  );
}

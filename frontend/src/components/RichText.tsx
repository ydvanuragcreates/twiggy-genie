// Renders the small subset of Markdown Genie uses (paragraphs, bullet/numbered lists, **bold**)
// as React elements. No HTML is ever injected, so model output can't inject markup.

const PRICE = /(₹\s?\d[\d,]*(?:\.\d+)?)/g;

/** Plain text with rupee amounts picked out. */
function prices(text: string, key: string): React.ReactNode[] {
  return text.split(PRICE).map((part, i) =>
    i % 2 === 1 ? (
      <span key={`${key}-r${i}`} className="whitespace-nowrap font-semibold tabular-nums text-ink">
        {part}
      </span>
    ) : (
      part
    ),
  );
}

function inline(text: string, key: string): React.ReactNode[] {
  return text.split(/(\*\*[^*]+\*\*)/g).flatMap((part, i) =>
    part.startsWith("**") && part.endsWith("**") && part.length > 4 ? (
      <strong key={`${key}-${i}`} className="font-semibold text-ink">
        {part.slice(2, -2)}
      </strong>
    ) : (
      prices(part, `${key}-${i}`)
    ),
  );
}

export function RichText({ text }: { text: string }) {
  const blocks: React.ReactNode[] = [];
  let list: { ordered: boolean; start: number; items: string[] } | null = null;
  let para: string[] = [];

  const flushPara = () => {
    if (para.length) {
      const k = `p${blocks.length}`;
      // A question to the user stands out: it's what Genie needs from them next.
      const question = para[para.length - 1].trim().endsWith("?");
      blocks.push(
        <p key={k} className={question ? "font-medium text-ink" : undefined}>
          {para.flatMap((line, i) => (i ? [<br key={`${k}-br${i}`} />, ...inline(line, `${k}-${i}`)] : inline(line, `${k}-${i}`)))}
        </p>,
      );
      para = [];
    }
  };
  const flushList = () => {
    if (list) {
      const k = `l${blocks.length}`;
      const { ordered, start } = list;
      const items = list.items.map((it, i) => (
        <li
          key={`${k}-${i}`}
          className={ordered ? "flex gap-2.5 rounded-xl bg-white px-3 py-2 ring-1 ring-line" : "flex gap-2.5"}
        >
          {ordered ? (
            <span className="mt-0.5 flex size-5 shrink-0 items-center justify-center rounded-full bg-brand-500 text-[11px] font-bold text-white" aria-hidden>
              {start + i}
            </span>
          ) : (
            <span className="mt-[0.6em] size-1.5 shrink-0 rounded-full bg-brand-400" aria-hidden />
          )}
          <span className="min-w-0">{inline(it, `${k}-${i}`)}</span>
        </li>
      ));
      blocks.push(
        ordered ? (
          <ol key={k} start={start} className="space-y-1.5">
            {items}
          </ol>
        ) : (
          <ul key={k} className="space-y-1">
            {items}
          </ul>
        ),
      );
      list = null;
    }
  };

  for (const raw of text.split("\n")) {
    const line = raw.trimEnd();
    const bullet = line.match(/^\s*[-*•]\s+(.*)$/);
    const numbered = line.match(/^\s*(\d+)[.)]\s+(.*)$/);
    if (bullet || numbered) {
      flushPara();
      const ordered = Boolean(numbered);
      if (!list || list.ordered !== ordered) {
        flushList();
        list = { ordered, start: numbered ? Number(numbered[1]) : 1, items: [] };
      }
      list.items.push(bullet ? bullet[1] : numbered![2]);
    } else if (!line.trim()) {
      // A blank line ends a paragraph; a list stays open in case the next item follows.
      flushPara();
    } else if (list && /^\s{2,}\S/.test(raw)) {
      // An indented continuation line belongs to the previous list item.
      list.items[list.items.length - 1] += ` · ${line.trim()}`;
    } else {
      flushList();
      para.push(line);
    }
  }
  flushPara();
  flushList();
  return <div className="space-y-2.5 leading-relaxed text-ink/80">{blocks}</div>;
}

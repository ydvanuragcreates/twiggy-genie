import { Plug, ShieldCheck, Sparkles } from "lucide-react";

import { FoodTile, Logo, Wordmark } from "./ui";

const PROMISES = [
  { icon: Sparkles, title: "Just say what you want", text: "“Something spicy under ₹300 in 30 minutes.” Genie does the searching." },
  { icon: ShieldCheck, title: "Your diet and allergies, enforced", text: "Checked by Twiggy itself on every dish, not left to the AI." },
  { icon: Plug, title: "Works in your AI assistant too", text: "Order from Claude, Cursor or any MCP client with the same rules." },
];

const COLLAGE = [
  { name: "Chicken Biryani", cls: "right-[-3rem] top-16 size-56" },
  { name: "Masala Dosa", cls: "right-40 top-8 size-32" },
  { name: "Pav Bhaji", cls: "right-28 top-52 size-28" },
  { name: "Gulab Jamun", cls: "right-[-1rem] top-[17rem] size-24" },
];

export function AuthCard({ title, subtitle, children }: { title: string; subtitle: string; children: React.ReactNode }) {
  return (
    <div className="flex min-h-dvh bg-surface">
      <aside className="relative hidden w-[44%] max-w-xl flex-col justify-between overflow-hidden bg-brand-500 p-10 text-white lg:flex">
        <div className="pointer-events-none absolute -right-24 -top-24 size-96 rounded-full bg-brand-400/60" aria-hidden />
        <div className="pointer-events-none absolute -bottom-32 -left-20 size-96 rounded-full bg-brand-600/60" aria-hidden />
        <div className="pointer-events-none absolute inset-0" aria-hidden>
          {COLLAGE.map((c) => (
            <span key={c.name} className={`absolute overflow-hidden rounded-full border-4 border-white/90 shadow-2xl ${c.cls}`}>
              <FoodTile name={c.name} size="fill" />
            </span>
          ))}
        </div>

        <span className="relative flex items-center gap-2.5 text-xl font-extrabold">
          <Logo className="bg-white/20 shadow-none ring-1 ring-white/30" />
          Twiggy Genie
        </span>

        <div className="relative">
          <h2 className="text-5xl font-extrabold leading-[1.05] tracking-tight">
            Dinner, sorted
            <br />
            in one sentence.
          </h2>
          <ul className="mt-8 space-y-5">
            {PROMISES.map(({ icon: Icon, title, text }) => (
              <li key={title} className="flex gap-3">
                <span className="flex size-9 shrink-0 items-center justify-center rounded-xl bg-white/15">
                  <Icon className="size-5" aria-hidden />
                </span>
                <span>
                  <span className="block font-semibold">{title}</span>
                  <span className="block text-sm text-white/80">{text}</span>
                </span>
              </li>
            ))}
          </ul>
        </div>
        <p className="relative text-xs text-white/70">
          Genie never places an order until you confirm the bill. ·{" "}
          <a href="/credits" className="underline">
            Photo credits
          </a>
        </p>
      </aside>

      <main className="flex flex-1 items-center justify-center px-4 py-10">
        <div className="w-full max-w-md">
          <div className="mb-8 flex justify-center lg:hidden">
            <Wordmark />
          </div>
          <h1 className="text-3xl font-extrabold tracking-tight text-ink">{title}</h1>
          <p className="mt-1.5 text-[15px] text-muted">{subtitle}</p>
          <div className="mt-7">{children}</div>
        </div>
      </main>
    </div>
  );
}

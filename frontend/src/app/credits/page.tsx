import Image from "next/image";
import Link from "next/link";

import { Wordmark } from "@/components/ui";
import { PHOTO_CREDITS } from "@/lib/photos";

export const metadata = { title: "Photo credits · Twiggy Genie" };

const label = (key: string) => key.replace(/_/g, " ").replace(/^\w/, (c) => c.toUpperCase());

/** Attribution for the food photos (all freely licensed, from Wikimedia Commons). */
export default function CreditsPage() {
  const entries = Object.entries(PHOTO_CREDITS).filter(([, c]) => !("stand_in" in c));
  return (
    <main className="mx-auto max-w-4xl px-4 py-10">
      <Link href="/" aria-label="Back to Twiggy Genie">
        <Wordmark />
      </Link>
      <h1 className="mt-8 text-3xl font-extrabold tracking-tight text-ink">Photo credits</h1>
      <p className="mt-2 max-w-2xl text-[15px] text-muted">
        The restaurant data has no pictures, so each dish shows a freely licensed photo of that kind of dish from Wikimedia
        Commons. It is not the restaurant&apos;s own plate.
      </p>
      <div className="mt-8 flex gap-3 rounded-2xl bg-white p-3 shadow-card ring-1 ring-line">
        <span className="relative h-20 w-28 shrink-0 overflow-hidden rounded-xl bg-canvas">
          <Image src="/hero-food-poster.jpg" alt="Curry being tempered with chillies and spices" fill sizes="112px" className="object-cover" />
        </span>
        <span className="min-w-0 text-sm">
          <span className="block font-bold text-ink">Start screen video</span>
          <a href="https://www.pexels.com/video/4068140/" target="_blank" rel="noreferrer" className="block truncate text-brand-600 hover:underline">
            Close-up of cooking food, on Pexels
          </a>
          <a href="https://www.pexels.com/license/" target="_blank" rel="noreferrer license" className="text-xs text-muted underline">
            Pexels licence (free to use)
          </a>
        </span>
      </div>
      <div className="mt-3 flex gap-3 rounded-2xl bg-white p-3 shadow-card ring-1 ring-line">
        <span className="relative h-20 w-28 shrink-0 overflow-hidden rounded-xl bg-canvas">
          <Image src="/home-bg.jpg" alt="Paratha, curry, rice and spices on a dark table" fill sizes="112px" className="object-cover" />
        </span>
        <span className="min-w-0 text-sm">
          <span className="block font-bold text-ink">Start screen background</span>
          <a href="https://www.pexels.com/photo/20446397/" target="_blank" rel="noreferrer" className="block truncate text-brand-600 hover:underline">
            Indian meal with spices, on Pexels
          </a>
          <a href="https://www.pexels.com/license/" target="_blank" rel="noreferrer license" className="text-xs text-muted underline">
            Pexels licence (free to use)
          </a>
        </span>
      </div>
      <ul className="mt-4 grid gap-4 sm:grid-cols-2">
        {entries.map(([key, c]) => (
          <li key={key} className="flex gap-3 rounded-2xl bg-white p-3 shadow-card ring-1 ring-line">
            <span className="relative size-20 shrink-0 overflow-hidden rounded-xl bg-canvas">
              <Image src={`/food/${c.file}`} alt={label(key)} fill sizes="80px" className="object-cover" />
            </span>
            <span className="min-w-0 text-sm">
              <span className="block font-bold text-ink">{label(key)}</span>
              <a href={c.source} target="_blank" rel="noreferrer" className="block truncate text-brand-600 hover:underline">
                {c.title}
              </a>
              <span className="block truncate text-muted">by {c.author}</span>
              <a href={c.license_url || c.source} target="_blank" rel="noreferrer license" className="text-xs text-muted underline">
                {c.license}
              </a>
            </span>
          </li>
        ))}
      </ul>
    </main>
  );
}

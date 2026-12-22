import type { OrderStatus, VegType } from "./types";

export const rupees = (n: number) => `₹${n.toLocaleString("en-IN")}`;

export const time = (iso: string) =>
  new Date(iso).toLocaleTimeString("en-IN", { hour: "numeric", minute: "2-digit" });

export const STATUS_LABEL: Record<OrderStatus, string> = {
  PLACED: "Order placed",
  ACCEPTED: "Restaurant accepted",
  PREPARING: "Preparing your food",
  OUT_FOR_DELIVERY: "Out for delivery",
  DELIVERED: "Delivered",
  CANCELLED: "Cancelled",
};

export const VEG_LABEL: Record<VegType, string> = { veg: "Veg", egg: "Egg", nonveg: "Non-veg" };

export const allergenLabel = (a: string) => a.replace("_", " ");

export function cn(...parts: (string | false | null | undefined)[]) {
  return parts.filter(Boolean).join(" ");
}

/** A food picture for a dish: the dataset has no images, so an emoji on a tinted tile. */
const DISH_VISUALS: [RegExp, string, string][] = [
  [/biryani/i, "🍛", "bg-amber-100"],
  [/dosa|paratha|bhature/i, "🫓", "bg-yellow-100"],
  [/idli|upma|khichdi/i, "🥣", "bg-lime-100"],
  [/vada pav|pav bhaji|dabeli/i, "🍔", "bg-orange-100"],
  [/vada/i, "🍩", "bg-amber-100"],
  [/thali/i, "🍱", "bg-orange-100"],
  [/noodle/i, "🍜", "bg-red-100"],
  [/fried rice|jeera rice|lemon rice/i, "🍚", "bg-yellow-50"],
  [/manchurian|kung pao|chilli/i, "🥡", "bg-red-100"],
  [/prawn/i, "🍤", "bg-sky-100"],
  [/crab/i, "🦀", "bg-sky-100"],
  [/fish/i, "🐟", "bg-sky-100"],
  [/salad|bowl|sprouts/i, "🥗", "bg-lime-100"],
  [/roll/i, "🌯", "bg-orange-100"],
  [/puri|chaat/i, "🥙", "bg-yellow-100"],
  [/brownie/i, "🍫", "bg-pink-100"],
  [/custard|rasmalai/i, "🍮", "bg-pink-100"],
  [/jamun/i, "🍡", "bg-pink-100"],
  [/chikki/i, "🥜", "bg-amber-100"],
  [/chicken|mutton|rogan/i, "🍗", "bg-orange-100"],
  [/paneer|dal|chole|masala/i, "🥘", "bg-orange-100"],
];

export function dishVisual(name: string): { emoji: string; tint: string } {
  for (const [re, emoji, tint] of DISH_VISUALS) if (re.test(name)) return { emoji, tint };
  return { emoji: "🍽️", tint: "bg-cream-200" };
}

const CUISINE_VISUALS: Record<string, { emoji: string; tint: string }> = {
  "South Indian": { emoji: "🫓", tint: "bg-yellow-100" },
  "North Indian": { emoji: "🥘", tint: "bg-orange-100" },
  Chinese: { emoji: "🥡", tint: "bg-red-100" },
  "Street Food": { emoji: "🥙", tint: "bg-amber-100" },
  Healthy: { emoji: "🥗", tint: "bg-lime-100" },
  Seafood: { emoji: "🦐", tint: "bg-sky-100" },
  Biryani: { emoji: "🍛", tint: "bg-amber-100" },
  Desserts: { emoji: "🍨", tint: "bg-pink-100" },
};

export const cuisineVisual = (cuisine: string) => CUISINE_VISUALS[cuisine] ?? { emoji: "🍽️", tint: "bg-cream-200" };

export function greeting(now = new Date()) {
  const h = now.getHours();
  return h < 5 ? "Late-night cravings" : h < 12 ? "Good morning" : h < 17 ? "Good afternoon" : "Good evening";
}

export const initials = (name: string | null | undefined, email = "") =>
  (name?.trim() || email).split(/[\s@.]+/).filter(Boolean).slice(0, 2).map((p) => p[0]!.toUpperCase()).join("");

export interface Suggestion {
  emoji: string;
  title: string;
  text: string;
}

/** Two ideas that suit the time of day, for the empty chat. */
export function timeOfDaySuggestions(now = new Date()): { label: string; items: Suggestion[] } {
  const h = now.getHours();
  if (h >= 5 && h < 11)
    return {
      label: "Breakfast ideas",
      items: [
        { emoji: "🫓", title: "South Indian breakfast", text: "A dosa or idli breakfast under ₹200" },
        { emoji: "🥣", title: "Light start", text: "Something light and healthy that arrives in 25 minutes" },
      ],
    };
  if (h >= 11 && h < 16)
    return {
      label: "Lunch ideas",
      items: [
        { emoji: "🍱", title: "Thali lunch", text: "A filling thali for lunch" },
        { emoji: "🥗", title: "Light lunch", text: "A light lunch, nothing fried" },
      ],
    };
  if (h >= 16 && h < 19)
    return {
      label: "Tea-time snacks",
      items: [
        { emoji: "🥙", title: "Chaat time", text: "Some street food under ₹150" },
        { emoji: "🍔", title: "Pav bhaji or vada pav", text: "Pav bhaji or vada pav, quick" },
      ],
    };
  if (h >= 19 && h < 23)
    return {
      label: "Dinner ideas",
      items: [
        { emoji: "🍛", title: "Biryani night", text: "Best biryani near me" },
        { emoji: "🥘", title: "Dinner for two", text: "A North Indian dinner for two under ₹800" },
      ],
    };
  return {
    label: "Late-night cravings",
    items: [
      { emoji: "🍮", title: "Something sweet", text: "A dessert under ₹200" },
      { emoji: "🍜", title: "Midnight noodles", text: "Hot noodles that arrive fast" },
    ],
  };
}

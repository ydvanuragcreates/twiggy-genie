// Food photos. The dataset has no images, so each dish name is matched to a freely licensed
// photo of that kind of dish (Wikimedia Commons; credits in food-photos.json and on /credits).
// A photo shows the type of dish, not the restaurant's own plate.

import credits from "./food-photos.json";

export interface PhotoCredit {
  file: string;
  title: string;
  author: string;
  license: string;
  license_url: string;
  source: string;
  /** Set when the photo stands in for a dish type that had no suitable free photo (e.g. prawns use the crab photo). */
  stand_in?: boolean;
}

export const PHOTO_CREDITS = credits as Record<string, PhotoCredit>;

// First match wins, so specific names come before general ones.
const DISH_PHOTO: [RegExp, string][] = [
  [/egg biryani/i, "egg_biryani"],
  [/biryani/i, "biryani"],
  [/dosa/i, "dosa"],
  [/idli/i, "idli"],
  [/vada pav/i, "vada_pav"],
  [/medu vada/i, "vada"],
  [/upma/i, "upma"],
  [/khichdi/i, "khichdi"],
  [/paratha/i, "paratha"],
  [/chole|bhature/i, "chole"],
  [/kadai paneer/i, "kadai_paneer"],
  [/chilli paneer/i, "chilli_paneer"],
  [/paneer tikka salad|quinoa|salad/i, "salad"],
  [/paneer/i, "paneer"],
  [/dal/i, "dal"],
  [/thali/i, "thali"],
  [/lemon rice/i, "lemon_rice"],
  [/jeera rice/i, "jeera_rice"],
  [/fried rice/i, "fried_rice"],
  [/noodle/i, "noodles"],
  [/manchurian/i, "manchurian"],
  [/kung pao/i, "kung_pao"],
  [/butter chicken/i, "butter_chicken"],
  [/chettinad/i, "chicken_curry"],
  [/rogan josh/i, "rogan_josh"],
  [/fish/i, "fish_fry"],
  [/prawn/i, "prawn"],
  [/crab/i, "crab"],
  [/chicken bowl/i, "chicken_bowl"],
  [/sprouts/i, "sprouts"],
  [/roll/i, "roll"],
  [/pani puri/i, "pani_puri"],
  [/bhel/i, "bhel"],
  [/pav bhaji/i, "pav_bhaji"],
  [/dabeli/i, "dabeli"],
  [/brownie/i, "brownie"],
  [/jamun/i, "gulab_jamun"],
  [/rasmalai/i, "rasmalai"],
  [/custard/i, "custard"],
  [/chikki/i, "chikki"],
];

const CUISINE_PHOTO: Record<string, string> = {
  "South Indian": "dosa",
  "North Indian": "paneer",
  Chinese: "noodles",
  "Street Food": "pav_bhaji",
  Healthy: "salad",
  Seafood: "prawn",
  Biryani: "biryani",
  Desserts: "gulab_jamun",
};

const url = (key: string | undefined) => (key && PHOTO_CREDITS[key] ? `/food/${PHOTO_CREDITS[key].file}` : null);

/** The photo for a dish name, or null if there is none (callers fall back to an emoji tile). */
export function dishPhoto(name: string): string | null {
  return url(DISH_PHOTO.find(([re]) => re.test(name))?.[1]);
}

export function cuisinePhoto(cuisine: string): string | null {
  return url(CUISINE_PHOTO[cuisine]);
}

/** Food categories for the "What's on your mind?" row: a photo and what to ask Genie. */
export const CATEGORIES: { label: string; photo: string; ask: string }[] = [
  { label: "Biryani", photo: "biryani", ask: "Show me the best biryani near me" },
  { label: "Dosa", photo: "dosa", ask: "I want a crispy dosa" },
  { label: "Chinese", photo: "noodles", ask: "Something Chinese, like noodles or manchurian" },
  { label: "Paneer", photo: "paneer", ask: "A paneer curry for dinner" },
  { label: "Street food", photo: "pav_bhaji", ask: "Some street food: pav bhaji, chaat or vada pav" },
  { label: "Healthy", photo: "salad", ask: "Something healthy and light" },
  { label: "Seafood", photo: "prawn", ask: "Fresh seafood: prawns or fish" },
  { label: "Desserts", photo: "gulab_jamun", ask: "A dessert to finish the meal" },
];

export const categoryPhoto = (key: string) => url(key);

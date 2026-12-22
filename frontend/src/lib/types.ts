// Mirrors the backend's Pydantic schemas (backend/app/schemas). Keep in sync.

export type Diet = "veg" | "egg" | "nonveg" | "jain";
export type VegType = "veg" | "egg" | "nonveg";
export type Allergen = "gluten" | "dairy" | "peanut" | "tree_nut" | "soy" | "egg" | "shellfish";
export type OrderStatus = "PLACED" | "ACCEPTED" | "PREPARING" | "OUT_FOR_DELIVERY" | "DELIVERED" | "CANCELLED";

export const DIETS: { value: Diet; label: string }[] = [
  { value: "veg", label: "Vegetarian" },
  { value: "egg", label: "Eggetarian" },
  { value: "nonveg", label: "Non-vegetarian" },
  { value: "jain", label: "Jain" },
];

export const ALLERGENS: { value: Allergen; label: string }[] = [
  { value: "peanut", label: "Peanut" },
  { value: "tree_nut", label: "Tree nuts" },
  { value: "dairy", label: "Dairy" },
  { value: "gluten", label: "Gluten" },
  { value: "soy", label: "Soy" },
  { value: "egg", label: "Egg" },
  { value: "shellfish", label: "Shellfish" },
];

export const ORDER_STEPS: OrderStatus[] = ["PLACED", "ACCEPTED", "PREPARING", "OUT_FOR_DELIVERY", "DELIVERED"];

export interface Profile {
  full_name: string | null;
  address_line: string | null;
  city: string | null;
  lat: number | null;
  lng: number | null;
  diet: Diet | null;
  allergens: Allergen[];
  default_budget: number | null;
}

export interface User {
  id: string;
  email: string;
  is_eval: boolean;
  profile: Profile;
}

export interface TokenResponse {
  access_token: string;
  token_type: string;
  expires_in: number;
  user: User;
}

export interface Dish {
  id: string;
  restaurant_id: string;
  name: string;
  veg_type: VegType;
  jain_friendly: boolean;
  spice_level: number;
  allergens: Allergen[];
  price: number;
  prep_minutes: number;
  rating: number;
  eta_minutes?: number | null;
  safe_for_user?: boolean;
  unsafe_reasons?: string[];
}

// `description` is deliberately not modelled: it is untrusted restaurant text and the UI never shows it.
export interface Restaurant {
  id: string;
  name: string;
  city: string;
  cuisine: string;
  rating: number;
  price_band: number;
  open_hours: string;
  is_open: boolean;
  orderable: boolean;
  distance_km: number;
  travel_minutes: number;
}

export interface RestaurantResult extends Restaurant {
  eta_minutes: number;
  matching_dishes: number;
  top_dishes: Dish[];
}

export interface AppliedConstraints {
  city: string;
  diet: Diet | null;
  diet_known: boolean;
  excluded_allergens: Allergen[];
  location_source: "profile" | "city_centre";
}

export interface SearchResult {
  constraints: AppliedConstraints;
  total_matches: number;
  restaurants: RestaurantResult[];
}

export interface MenuResult {
  restaurant: Restaurant;
  constraints: AppliedConstraints;
  dishes: Dish[];
  hidden_unsafe: number;
}

export interface CartLine {
  dish_id: string;
  name: string;
  unit_price: number;
  quantity: number;
  line_total: number;
  veg_type: VegType;
  spice_level: number;
  allergens: Allergen[];
}

export interface Pricing {
  subtotal: number;
  delivery_fee: number;
  taxes: number;
  total: number;
}

export interface Cart {
  cart_version: number;
  restaurant: Restaurant | null;
  items: CartLine[];
  pricing: Pricing;
  eta_minutes: number | null;
  item_count: number;
  warnings: string[];
}

export interface OrderPreview {
  confirmation_id: string;
  expires_at: string;
  cart: Cart;
  delivery_to: string;
  requires_high_value_ack: boolean;
  message: string;
}

export interface StatusEvent {
  status: OrderStatus;
  at: string;
  note: string | null;
}

export interface Order {
  id: string;
  status: OrderStatus;
  restaurant_id: string;
  restaurant_name: string;
  items: { dish_id: string; dish_name: string; unit_price: number; quantity: number; line_total: number }[];
  pricing: Pricing;
  eta_minutes: number;
  placed_at: string;
  estimated_delivery_at: string;
  delivery_to: string;
  history: StatusEvent[];
  next_status: OrderStatus | null;
  cancellable: boolean;
}

export interface Conversation {
  id: string;
  title: string;
  created_at: string;
  updated_at: string;
}

export type TranscriptEntry =
  | { role: "user"; content: string }
  | { role: "assistant"; content: string }
  | { role: "tool_call"; id: string; name: string; args: Record<string, unknown> }
  | {
      role: "tool_result";
      id: string;
      name: string;
      ok: boolean;
      data: unknown;
      error: { code: string; message: string } | null;
    };

export interface ConversationDetail extends Conversation {
  messages: TranscriptEntry[];
}

// Server-Sent Events from POST /api/conversations/{id}/messages
export type ChatEvent =
  | { type: "token"; text: string }
  | { type: "tool_call"; id: string; name: string; args: Record<string, unknown> }
  | {
      type: "tool_result";
      id: string;
      name: string;
      ok: boolean;
      data: unknown;
      error: { code: string; message: string } | null;
    }
  | { type: "done"; usage: { input_tokens: number; output_tokens: number }; tool_calls: number }
  | { type: "error"; code: string; message: string };

/** A restaurant the user orders from, and what they last had there (GET /api/orders/usual). */
export interface UsualOrder {
  restaurant: Restaurant;
  order_id: string;
  times_ordered: number;
  last_ordered_at: string;
  items: { dish_id: string; name: string; quantity: number; unit_price: number; veg_type: VegType; available: boolean }[];
  subtotal: number;
  orderable: boolean;
}


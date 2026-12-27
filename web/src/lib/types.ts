export type Diet = "veg" | "jain" | "eggetarian" | "nonveg";

export const CITIES = ["Bengaluru", "Mumbai", "Delhi", "Hyderabad", "Chennai", "Pune"] as const;
export const ALLERGENS = ["gluten", "tree_nut", "peanut", "soy", "dairy", "egg", "shellfish"] as const;

export interface UserProfile {
  id: string;
  email: string;
  full_name: string;
  city: string;
  delivery_address: string;
  lat: number;
  lng: number;
  diet: Diet;
  allergens: string[];
  budget: number | null;
  is_eval_user: boolean;
}

export interface SafeRestaurant {
  id: string;
  name: string;
  city: string;
  cuisine: string;
  rating: number;
  open_hours: string;
  is_open: boolean;
  open_now: boolean;
  price_band: number;
  eta_minutes?: number | null;
  distance_km?: number | null;
  closed_reason?: string | null;
}

export interface CartItem {
  id: string;
  restaurant_id: string;
  name: string;
  veg_type: string;
  jain_friendly: boolean;
  spice_level: number;
  allergens: string[];
  price: number;
  prep_minutes: number;
  rating: number;
  quantity: number;
  line_total: number;
}

export interface CartState {
  cart_id: string;
  restaurant: SafeRestaurant | null;
  items: CartItem[];
  item_count: number;
  subtotal: number;
  delivery_fee: number;
  total: number;
  eta_minutes: number | null;
  delivery_address: string;
  over_budget: boolean;
  user_budget: number | null;
  requires_high_value_confirm: boolean;
}

export interface OrderPreview {
  confirmation_id: string;
  restaurant: SafeRestaurant;
  items: Array<{
    dish_id: string;
    name: string;
    veg_type: string;
    jain_friendly: boolean;
    unit_price: number;
    quantity: number;
    line_total: number;
  }>;
  subtotal: number;
  delivery_fee: number;
  total: number;
  eta_minutes: number;
  delivery_address: string;
  over_budget: boolean;
  user_budget: number | null;
  requires_high_value_confirm: boolean;
  high_value_threshold: number;
  warnings: string[];
  expires_at: string;
}

export interface OrderRecord {
  order_id: string;
  order_code: string;
  restaurant: SafeRestaurant;
  status: "PLACED" | "ACCEPTED" | "PREPARING" | "OUT_FOR_DELIVERY" | "DELIVERED" | "CANCELLED";
  cancellable: boolean;
  delivery_address: string;
  subtotal: number;
  delivery_fee: number;
  total: number;
  eta_minutes: number;
  placed_at: string;
  status_updated_at: string;
  items: Array<{
    dish_id: string;
    dish_name: string;
    veg_type: string;
    jain_friendly: boolean;
    unit_price: number;
    quantity: number;
    line_total: number;
  }>;
  events: Array<{
    from_status: string | null;
    to_status: string;
    note: string;
    created_at: string;
  }>;
}

export interface ToolTraceEntry {
  name: string;
  arguments: Record<string, unknown>;
  is_error?: boolean;
  result?: unknown;
}

export interface ChatBubble {
  id: string;
  role: "user" | "assistant";
  content: string;
  trace?: ToolTraceEntry[];
  preview?: OrderPreview;
  order?: OrderRecord;
}

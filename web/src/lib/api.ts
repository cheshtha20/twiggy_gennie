import type { CartState, Diet, OrderPreview, OrderRecord, UserProfile } from "./types";

const API_BASE = (process.env.NEXT_PUBLIC_API_URL || "http://localhost:8000").replace(/\/$/, "");

async function apiFetch<T>(path: string, token?: string | null, init?: RequestInit): Promise<T> {
  const headers: Record<string, string> = {
    "Content-Type": "application/json",
    ...(init?.headers as Record<string, string> | undefined),
  };
  if (token) {
    headers["Authorization"] = `Bearer ${token}`;
  }
  const resp = await fetch(`${API_BASE}${path}`, { ...init, headers });
  const data = await resp.json().catch(() => ({}));
  if (!resp.ok) {
    const msg = data?.error?.message || data?.detail || `Request failed (${resp.status})`;
    throw new Error(msg);
  }
  return data as T;
}

export async function signup(payload: {
  email: string;
  password: string;
  full_name: string;
  city: string;
  delivery_address: string;
  diet: Diet;
  allergens: string[];
  budget: number | null;
}): Promise<{ token: string; user: UserProfile }> {
  return apiFetch("/api/auth/signup", null, { method: "POST", body: JSON.stringify(payload) });
}

export async function login(email: string, password: string): Promise<{ token: string; user: UserProfile }> {
  return apiFetch("/api/auth/login", null, { method: "POST", body: JSON.stringify({ email, password }) });
}

export async function fetchProfile(token: string): Promise<{ user: UserProfile }> {
  return apiFetch("/api/profile", token);
}

export async function updateProfile(
  token: string,
  payload: Partial<Pick<UserProfile, "full_name" | "city" | "delivery_address" | "diet" | "allergens" | "budget">>
): Promise<{ user: UserProfile }> {
  return apiFetch("/api/profile", token, { method: "PUT", body: JSON.stringify(payload) });
}

export async function fetchCart(token: string): Promise<CartState> {
  return apiFetch("/api/cart", token);
}

export async function updateCartItemQty(token: string, dishId: string, quantity: number): Promise<CartState> {
  return apiFetch(`/api/cart/items/${dishId}`, token, { method: "PATCH", body: JSON.stringify({ quantity }) });
}

export async function clearCart(token: string): Promise<CartState> {
  return apiFetch("/api/cart", token, { method: "DELETE" });
}

export async function previewOrder(token: string): Promise<OrderPreview> {
  return apiFetch("/api/orders/preview", token, { method: "POST" });
}

export async function placeOrder(token: string, confirmationId: string, confirmHighValue = false): Promise<OrderRecord> {
  return apiFetch("/api/orders", token, {
    method: "POST",
    body: JSON.stringify({ confirmation_id: confirmationId, confirm_high_value: confirmHighValue }),
  });
}

export async function fetchOrders(token: string): Promise<{ orders: OrderRecord[] }> {
  return apiFetch("/api/orders", token);
}

export async function cancelOrder(token: string, orderId: string, reason = "Cancelled from web app"): Promise<OrderRecord> {
  return apiFetch(`/api/orders/${orderId}/cancel`, token, { method: "POST", body: JSON.stringify({ reason }) });
}

export async function streamGenieChat(
  token: string,
  message: string,
  sessionId: string | null,
  onEvent: (evt: Record<string, unknown>) => void
): Promise<void> {
  const resp = await fetch(`${API_BASE}/api/chat/stream`, {
    method: "POST",
    headers: {
      "Content-Type": "application/json",
      Authorization: `Bearer ${token}`,
      Accept: "text/event-stream",
    },
    body: JSON.stringify({ message, session_id: sessionId }),
  });

  if (!resp.ok || !resp.body) {
    const errText = await resp.text().catch(() => "");
    throw new Error(errText || `Chat stream failed (${resp.status})`);
  }

  const reader = resp.body.getReader();
  const decoder = new TextDecoder();
  let buffer = "";

  while (true) {
    const { value, done } = await reader.read();
    if (done) break;
    buffer += decoder.decode(value, { stream: true });
    const parts = buffer.split("\n\n");
    buffer = parts.pop() || "";
    for (const chunk of parts) {
      const lines = chunk.split("\n");
      for (const line of lines) {
        if (line.startsWith("data:")) {
          const raw = line.slice(5).trim();
          if (!raw) continue;
          try {
            onEvent(JSON.parse(raw));
          } catch {
            // ignore keepalives / partial frames
          }
        }
      }
    }
  }
}

export async function subscribeOrderEvents(
  token: string,
  orderId: string,
  onUpdate: (order: OrderRecord) => void,
  signal: AbortSignal
): Promise<void> {
  const resp = await fetch(`${API_BASE}/api/orders/${orderId}/events`, {
    headers: { Authorization: `Bearer ${token}`, Accept: "text/event-stream" },
    signal,
  });
  if (!resp.ok || !resp.body) return;
  const reader = resp.body.getReader();
  const decoder = new TextDecoder();
  let buf = "";
  while (true) {
    const { value, done } = await reader.read();
    if (done) break;
    buf += decoder.decode(value, { stream: true });
    const chunks = buf.split("\n\n");
    buf = chunks.pop() || "";
    for (const ch of chunks) {
      for (const line of ch.split("\n")) {
        if (line.startsWith("data:")) {
          const raw = line.slice(5).trim();
          if (raw) {
            try {
              onUpdate(JSON.parse(raw) as OrderRecord);
            } catch {
              // ignore malformed keepalive
            }
          }
        }
      }
    }
  }
}

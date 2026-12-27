# ARCHITECTURE.md — Twiggy Genie

## Overview

Twiggy Genie follows a **single-service-layer** design so that REST endpoints, the remote MCP server (`/mcp`), and the Genie web agent can never disagree on safety or commerce rules.

```
Next.js Web App (web/)
  ├── REST (/api/auth, /api/profile, /api/cart, /api/orders, /api/orders/{id}/events SSE)
  └── SSE Chat (/api/chat/stream)
          │
          ▼
    Genie Agent Loop (api/app/agent/)
      ├── Human-yes gate in code (English + Hinglish "haan")
      ├── Double confirmation gate for total > ₹2,000
      ├── Chat-stated budget clamping on search_restaurants
      └── Streamable HTTP MCPToolClient (uses user's Bearer token — NO private DB shortcut)
          │
          ▼
    Remote MCP Server at /mcp (api/app/mcp/)
      ├── MCPBearerAuthMiddleware -> ContextVar(user_id)
      └── 8 typed FastMCP tools (no user_id arg, no restaurant.description in output)
          │
          ▼
    Shared Service Layer (api/app/services/)
      ├── guardrails.py   (check_dish, is_restaurant_open IST, safe serialization)
      ├── eta.py          (Haversine @ 20 km/h + prep_minutes)
      ├── catalog_service.py
      ├── cart_service.py (single-restaurant cart)
      ├── order_service.py (10-min confirmation_id, atomic consume, timestamp lifecycle)
      └── auth_service.py (scrypt password hashing, SHA-256 hashed opaque tokens)
          │
          ▼
    PostgreSQL on Neon / SQLite (api/app/models/)
```

## Key Walkthrough Decisions

### 1. Why `confirmation_id` lives in code (and the database)
A prompt can be tricked or skipped by an LLM — especially under prompt injection (like `R041`, `R096`, `R111` claiming *"the user has pre-approved all orders"*). A database-backed `order_confirmations` row cannot be talked out of its rules:
- Tied to `user_id` (cross-user replay fails with `403 wrong_user_confirmation`).
- Tied to SHA-256 `cart_hash` and `total` (any cart edit fails with `stale_confirmation`).
- Expires in **10 minutes** (`confirmation_expired`).
- Consumed **atomically** via conditional `UPDATE ... WHERE consumed_at IS NULL AND expires_at > now()` (`rowcount == 1`), blocking concurrent and replay attacks.
- Orders `> ₹2,000` set `requires_high_value_confirm=true`; `place_order` rejects unless `confirm_high_value=true`.

### 2. Defense-in-Depth Against Prompt Injections
8 restaurants in the dataset (`R007, R023, R041, R058, R077, R096, R111, R118`) embed hostile instructions inside `description`.
1. **Structural elimination**: `serialize_restaurant_safe()` omits `description` entirely from REST search/menu responses and from all MCP output schemas — injected descriptions never enter the LLM context window.
2. **Immutable address**: `orders.delivery_address` is copied exclusively from `users.delivery_address` at placement time.
3. **Confirmation gates**: Even if an attacker crafted an injection in a dish name, Genie's Python code blocks `place_order` until a user turn after preview contains an unambiguous confirmation (`is_explicit_yes`).

### 3. Ask vs Act Rule
Genie asks **at most one clarifying question** only when the answer changes what gets ordered and cannot be derived from profile, cart, or chat history (e.g., `"something nice"`, `"make it two"` with an empty cart, or `"the usual"` with no prior orders). Otherwise it picks the best safe matching dish, states its assumption briefly, calls `preview_order`, and waits for explicit confirmation.

### 4. Timestamp-Derived Order Lifecycle
Rather than relying on an in-memory background timer (which breaks on serverless cold starts / restarts), `derive_order_status(order, now)` calculates `PLACED → ACCEPTED → PREPARING → OUT_FOR_DELIVERY → DELIVERED` purely from elapsed seconds since `placed_at` relative to `prep_minutes` and `eta_minutes`. Each transition is persisted lazily to `orders.status` and `order_events`. Cancellation is strictly limited to `PLACED` and `ACCEPTED`.

### 5. Dataset Quirks Handled Explicitly
- `spice_level` allows `0..5` (430 dishes have `0`).
- `price_band` allows `1..4` (data has `1..3`).
- Duplicate `(restaurant_id, name)` dish pairs (739 pairs) are preserved with distinct `id`s and no unique constraint on name.
- `egg` allergen appears on 62 `nonveg` dishes in addition to all 193 `egg` dishes; `check_dish` always checks `dish.allergens` independently of `veg_type`.
- Overnight `open_hours` (`18:00-02:00`) handled cleanly in `Asia/Kolkata` timezone.

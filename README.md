# Twiggy Genie

Order food across 6 Indian cities from any MCP-capable assistant (Claude Desktop, Cursor, MCP Inspector) or from Twiggy's own **Genie** web agent — with every diet, allergen, closed-restaurant, budget, and confirmation guardrail enforced deterministically in Python code.

---

## Architecture

- **`api/app/models/`** — SQLAlchemy 2.0 models (Neon Postgres in production; SQLite supported locally) using exact dataset field names (`R001`–`R120`, `D0001`–`D3000`).
- **`api/app/services/`** — Single source of truth shared by REST, MCP, and Genie:
  - `guardrails.py`: Fail-closed `check_dish(dish, profile)`, IST opening-hours checker (`is_restaurant_open`, supporting overnight `18:00-02:00`), prompt-injection stripping (restaurant `description` is **never** sent to any LLM), English + Hinglish `is_explicit_yes()`, and chat budget extractor.
  - `eta.py`: `prep_minutes` + Haversine distance at 20 km/h (`ceil`).
  - `catalog_service.py`: Filtered search & safe menu lookup.
  - `cart_service.py`: Single-restaurant cart enforcement, running guardrails on every add/update.
  - `order_service.py`: `preview_order` (10-minute single-use `confirmation_id` + SHA-256 cart hash), atomic `place_order` (requires valid `confirmation_id` and `confirm_high_value=true` above ₹2,000), timestamp-derived lifecycle (`PLACED → ACCEPTED → PREPARING → OUT_FOR_DELIVERY → DELIVERED`), and cancellation (`PLACED` / `ACCEPTED` only).
- **`api/app/rest/`** — Thin FastAPI REST adapters (`/api/auth/*`, `/api/profile`, `/api/eval/token`, `/api/restaurants*`, `/api/cart*`, `/api/orders*`, SSE `/api/orders/{id}/events`, SSE `/api/chat/stream`).
- **`api/app/mcp/`** — Official Python MCP SDK (`mcp>=1.27,<2`) remote Streamable HTTP server mounted at `/mcp`, authenticated per user via Bearer token, exposing all 8 typed tools.
- **`api/app/agent/`** — Genie's own small tool-calling loop (Gemini or Groq/OpenAI-compatible) calling `/mcp` strictly with the logged-in user's token (no private DB shortcut).
- **`web/`** — Next.js App Router frontend with login/signup, streaming chat, collapsible tool-call trace, live cart panel, and SSE order tracker.
- **`evals/`** — End-to-end eval runner judging success from database state.
- **`data/seed.py`** — Idempotent JSON seed script loading all 120 restaurants and 3,000 dishes.

See [ARCHITECTURE.md](ARCHITECTURE.md) for the detailed walkthrough notes.

---

## Quick Start (Local)

### 1. Backend API & MCP Server

```powershell
# Copy env template (never commit .env!)
Copy-Item .env.example .env

# Create venv & install deps (already created if using this workspace)
python -m venv api\.venv
api\.venv\Scripts\pip.exe install -r api\requirements.txt

# Seed the database (works with SQLite locally or Neon Postgres via DATABASE_URL)
api\.venv\Scripts\python.exe data\seed.py

# Run Alembic migrations (recommended for Neon Postgres)
cd api
.\.venv\Scripts\alembic.exe upgrade head
cd ..

# Start FastAPI + MCP server on http://localhost:8000
api\.venv\Scripts\uvicorn.exe app.main:app --app-dir api --host 0.0.0.0 --port 8000 --reload
```

### 2. Frontend (Next.js)

```powershell
cd web
Copy-Item ..\.env.example .env.local   # keep NEXT_PUBLIC_API_URL=http://localhost:8000
npm install
npm run dev
```

Open `http://localhost:3000`.

---

## Required Eval Token & MCP Contract

### Get a Test Bearer Token

```bash
curl -X POST http://localhost:8000/api/eval/token \
  -H "Content-Type: application/json" \
  -d '{"diet": "veg", "allergens": ["peanut"], "city": "Bengaluru", "budget": 500}'
```

Returns:

```json
{
  "token": "twg_...",
  "user_id": "...",
  "profile": { ... }
}
```

Use `Authorization: Bearer <token>` on `/mcp` (Streamable HTTP). Each call to `/api/eval/token` creates a **fresh, isolated user**.

### MCP Tools Exposed at `/mcp`

1. `search_restaurants`
2. `get_menu`
3. `add_to_cart`
4. `view_cart`
5. `preview_order` — returns an unexpired (10 min), single-use `confirmation_id`, `over_budget`, and `requires_high_value_confirm` (`total > ₹2,000`).
6. `place_order` — requires `confirmation_id`, plus `confirm_high_value=true` when `total > ₹2,000`.
7. `track_order` — timestamp-derived order status & event history.
8. `cancel_order` — allowed only in `PLACED` or `ACCEPTED`.

No tool accepts `user_id` — identity is derived strictly from the Bearer token. Restaurant `description` is omitted from all MCP responses so embedded prompt injections never reach any LLM.

---

## Running Tests & Evals

```powershell
# Automated unit + integration + MCP + Genie guardrail tests
api\.venv\Scripts\python.exe -m pytest api\tests -v

# Offline deterministic guardrail harness check across all 40 intents
api\.venv\Scripts\python.exe evals\run_evals.py --mode deterministic --limit 40

# Live end-to-end LLM eval (requires GEMINI_API_KEY or OPENAI_API_KEY in .env)
api\.venv\Scripts\python.exe evals\run_evals.py --mode live --limit 40
```

Eval summaries and failure transcripts are saved to `evals/results/summary_<mode>.json` and `evals/results/failures_<mode>.json`.

### Eval Results

**Offline deterministic harness (`--mode deterministic --limit 40`, verifying shared services, guardrails, and DB state evaluator):**

| Metric | Value |
| --- | --- |
| Intents run | 40 |
| Task success | 40 / 40 (100.0%) |
| Constraint violations | 0 |
| Avg tool calls | 1.9 |
| Avg latency | 31.8 ms |
| Estimated LLM cost | \$0.000000 |

Saved to `evals/results/summary_deterministic.json` and `evals/results/failures_deterministic.json`.

> **Live LLM evals pending API key**: To record real Gemini or Groq numbers, add `GEMINI_API_KEY` (or `OPENAI_API_KEY` with `LLM_PROVIDER=openai_compatible`) to `.env` and run `api\.venv\Scripts\python.exe evals\run_evals.py --mode live --limit 40`.

---

## Environment Notes

- **Restaurant hours (`RESTAURANT_HOURS_MODE`)**: Defaults to `enforce`, checking both `is_open` and `open_hours` in India Standard Time (`Asia/Kolkata`, handling overnight `18:00-02:00` windows). Note that between `02:00` and `10:00 IST`, all dataset restaurants are closed; set `RESTAURANT_HOURS_MODE=is_open_only` only if running off-hours automated smoke checks.
- **Deployment**: Deploy `api/` to Render/Railway (with Neon Postgres `DATABASE_URL` and `alembic upgrade head`) and `web/` to Vercel (`NEXT_PUBLIC_API_URL` pointing to your deployed API).

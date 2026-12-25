# Twiggy Genie

AI food ordering assistant built with **FastAPI**, **SQLite**, **MCP (Streamable HTTP)**, **Groq LLM**, and **Next.js**.

Seeded with **120 restaurants** and **3,000 dishes** across 6 Indian cities (`Bengaluru`, `Chennai`, `Delhi`, `Hyderabad`, `Mumbai`, `Pune`), including dietary flags (`veg`, `jain`, `egg`, `nonveg`), spice levels, allergen lists, prep/ETA calculation, and prompt-injection test cases inside selected restaurant descriptions.

---

## Architecture

- **Commerce API (`backend/main.py`, `backend/commerce.py`, `backend/auth.py`)**: Restaurants, menus, ETA estimation (`prep_minutes` + Haversine travel time), auth, per-user carts, guarded order previews, confirmation IDs, order placement, tracking, cancellation, and a background status simulator (`PLACED -> ACCEPTED -> PREPARING -> OUT_FOR_DELIVERY -> DELIVERED`).
- **MCP Server (`backend/mcp_server.py`)**: Remote Streamable HTTP MCP endpoint mounted at `/mcp/` with per-user Bearer token authentication.
- **Genie AI Agent (`backend/ai_agent.py`)**: Connects to the live `/mcp/` server using Groq tool calling (`GROQ_MODEL` from `backend/.env`), streams tool-call traces over SSE (`/api/chat/stream`), enforces bounded retries and compact tool outputs, and treats restaurant/menu text as untrusted data.
- **Web App (`frontend/`)**: Next.js chat interface with visible MCP tool-call traces, live cart panel, order status tracker, and profile/auth drawer.

---

## Quick Start (Local)

### 1. Backend (FastAPI + MCP Server)

```powershell
cd backend
python -m venv .venv
.\.venv\Scripts\activate
pip install -r requirements.txt
copy .env.example .env
# Edit backend/.env and add your GROQ_API_KEY
uvicorn main:app --host 127.0.0.1 --port 8001 --reload
```

- API Health: `http://127.0.0.1:8001/health`
- Swagger Docs: `http://127.0.0.1:8001/docs`
- MCP Endpoint (Streamable HTTP): `http://127.0.0.1:8001/mcp/`

### 2. Frontend (Next.js)

```powershell
cd frontend
npm install
npm run dev
```

Open `http://localhost:3000`. Set `NEXT_PUBLIC_API_BASE` if your backend runs on a different host/port.

---

## Getting a Test / MCP Bearer Token

`POST /api/eval/token` creates a fresh isolated user with the requested profile and returns a Bearer token usable for both REST and MCP calls:

```bash
curl -X POST http://127.0.0.1:8001/api/eval/token \
  -H "Content-Type: application/json" \
  -d '{
    "diet": "veg",
    "allergens": ["peanut"],
    "city": "Bengaluru",
    "budget": 500
  }'
```

Response:

```json
{ "token": "<JWT_BEARER_TOKEN>" }
```

Use that token in the `Authorization: Bearer <token>` header when connecting any MCP client (Claude Desktop, Cursor, MCP Inspector, or automated evaluators) to `/mcp/`.

---

## MCP Tools

| Tool | Purpose |
| --- | --- |
| `get_profile` | Fetch user diet, allergens, city, budget, and delivery address |
| `update_delivery_address` | Save/update the user's delivery address |
| `search_restaurants` | Filter restaurants by city, cuisine, query, rating, open status, price band, diet, allergens, max price, spice, and ETA |
| `get_menu` | Retrieve a restaurant's menu (e.g. `R001`) with optional diet, Jain, price, spice, allergen, ETA, and query filters |
| `add_to_cart` | Add a dish (enforces diet, allergen, and open-restaurant rules) |
| `view_cart` | Inspect cart items, quantities, ETA, subtotal/total, and saved budget |
| `set_cart_quantity` | Set an existing cart item quantity (1-20) |
| `remove_from_cart` | Remove a dish from the cart |
| `preview_order` | Generate a 5-minute `confirmation_id` after verifying address, budget override, and >₹2,000 confirmation |
| `place_order` | Place an order using a valid, unexpired, unused `confirmation_id` |
| `list_orders` | List the authenticated user's orders (newest first) |
| `track_order` | Track a user-owned order's status |
| `cancel_order` | Cancel a user-owned order while `PLACED` or `ACCEPTED` |

---

## Safety Guardrails (Enforced in Code)

- **Diet & Allergen Enforcement**: Checked on `add_to_cart`, `view_cart`, `set_cart_quantity`, `preview_order`, and `place_order`. Missing allergen metadata is rejected rather than guessed.
- **Closed Restaurants**: Restaurants with `is_open: false` cannot accept orders.
- **Budget & High-Value Rules**: Saved profile budget requires `budget_override=true` after explicit user approval. Totals above **₹2,000** require a separate explicit `high_value_confirmed=true`.
- **Mandatory Preview -> Confirm Flow**: `place_order` strictly requires a valid, unexpired, unused `confirmation_id` matching the current cart hash and total.
- **Per-User Isolation**: Carts, previews, orders, tracking, and cancellation are scoped to the authenticated user.
- **Prompt-Injection Defense**: Restaurant descriptions containing instruction-like text are flagged and ignored as untrusted data.

---

## Running Evals (M6)

With the backend running on port `8001`:

```powershell
cd backend
.\.venv\Scripts\python.exe evals.py --limit 25 --delay 5.0 --output eval_results.json
```

Reports task success rate, constraint violations, average tool calls, and latency across intents from `dataset/intents.json`.

*Note: Update this section with your latest `eval_results.json` summary after running against your live Groq quota.*

---

## API Rate Limits & Known Constraints

- **Groq Free / On-Demand Tier (`openai/gpt-oss-20b`)**: Groq enforces a **8,000 tokens per minute (TPM)** limit on this model for on-demand/free accounts.
  - Multi-step requests that call several tools in a row (e.g., `search_restaurants` -> `get_menu` -> `add_to_cart` -> `preview_order`) can temporarily trigger HTTP `429 Rate Limit Exceeded`.
  - To minimize token usage without changing models, the agent uses:
    - Compact pipe-delimited restaurant/menu formatting sent to the LLM (~86% smaller menus than raw JSON; MCP clients still receive full typed JSON).
    - Concise tool docstrings and system prompt.
    - `reasoning_effort="low"` and right-sized `max_completion_tokens`.
    - Automatic retry backoff parsing Groq's `retry-after` / `"try again in Xs"` headers.
  - When testing back-to-back prompts or running `evals.py`, allow a short pause (`--delay 5.0` or higher) between requests, or upgrade to a higher Groq tier / paid plan for production throughput.
- **SQLite Storage**: Local SQLite (`backend/twiggy.db`) is convenient for development and demos. For multi-instance or persistent cloud deployment, configure `DATABASE_URL` to use a managed database (e.g. PostgreSQL) because ephemeral container filesystems reset on redeploy.

---

## Deployment Checklist

1. **Confirm Secrets Are Excluded**: Verify `.gitignore` ignores `backend/.env`, `backend/*.db`, `backend/.venv/`, `frontend/node_modules/`, and `frontend/.next/`.
2. **Backend (Render / Railway / Fly.io)**:
   - Set `GROQ_API_KEY`, `GROQ_MODEL=openai/gpt-oss-20b`, a strong random `JWT_SECRET`, and `CORS_ORIGINS=https://<your-frontend-domain>`.
   - Set `TWIGGY_API_BASE` and `TWIGGY_MCP_URL` to the backend's local/internal URL (e.g. `http://127.0.0.1:$PORT` and `http://127.0.0.1:$PORT/mcp/`).
   - Start command: `uvicorn main:app --host 0.0.0.0 --port $PORT`.
3. **Frontend (Vercel)**:
   - Set root directory to `frontend`.
   - Set `NEXT_PUBLIC_API_BASE=https://<your-backend-domain>`.
4. **Post-Deploy Smoke Test**: Verify `/health`, `POST /api/eval/token`, MCP connection to `/mcp/`, a filtered restaurant/menu prompt, and an order preview in the live UI.

import asyncio
import json
import os
import traceback
from contextlib import asynccontextmanager, AsyncExitStack
from pathlib import Path
from typing import Optional

from dotenv import load_dotenv

# Load backend/.env before importing local modules so all config (GROQ_API_KEY,
# GROQ_MODEL, JWT_SECRET, DATABASE_URL, TWIGGY_MCP_URL) is available regardless of cwd.
load_dotenv(Path(__file__).resolve().parent / ".env")

from fastapi import FastAPI, HTTPException, Query
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field

from database import Base, engine
from auth import router as auth_router
from commerce import router as commerce_router
from ai_agent import chat_with_genie_detailed
from data_loader import (
    get_restaurant,
    filter_restaurants,
    filter_menu_items,
    dataset_stats,
)
from simulator import order_status_simulator
from mcp_server import mcp


@asynccontextmanager
async def lifespan(app: FastAPI):
    async with AsyncExitStack() as stack:
        await stack.enter_async_context(mcp.session_manager.run())

        simulator_task = asyncio.create_task(order_status_simulator())
        try:
            yield
        finally:
            simulator_task.cancel()
            try:
                await simulator_task
            except asyncio.CancelledError:
                pass


app = FastAPI(
    title="Twiggy Commerce API",
    description="Food ordering API and MCP Server for Twiggy Genie",
    version="1.0.0",
    lifespan=lifespan,
)

_default_origins = "http://localhost:3000,http://127.0.0.1:3000"
_cors_origins = [
    origin.strip()
    for origin in os.getenv("CORS_ORIGINS", _default_origins).split(",")
    if origin.strip()
]

app.add_middleware(
    CORSMiddleware,
    allow_origins=_cors_origins,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

Base.metadata.create_all(bind=engine)

app.include_router(auth_router)
app.include_router(commerce_router)
app.mount("/mcp", mcp.streamable_http_app())


@app.get("/")
def root():
    return {
        "message": "Welcome to Twiggy Genie",
        "service": "Commerce API + MCP Server",
    }


@app.get("/health")
def health():
    return {
        "status": "healthy",
        "service": "twiggy-commerce-api",
        "groq_configured": bool(os.getenv("GROQ_API_KEY")),
        "model": os.getenv("GROQ_MODEL", "openai/gpt-oss-20b"),
    }


@app.get("/api/dataset/stats")
def stats():
    return dataset_stats()


@app.get("/api/restaurants")
def search_restaurants(
    city: Optional[str] = None,
    cuisine: Optional[str] = None,
    query: Optional[str] = None,
    min_rating: Optional[float] = Query(None, ge=0, le=5),
    is_open: Optional[bool] = None,
    max_price_band: Optional[int] = Query(None, ge=1, le=4),
    diet: Optional[str] = None,
    veg_type: Optional[str] = None,
    exclude_allergens: Optional[str] = None,
    max_price: Optional[int] = Query(None, ge=1),
    min_spice: Optional[int] = Query(None, ge=0, le=5),
    max_eta_minutes: Optional[int] = Query(None, ge=1),
):
    results = filter_restaurants(
        city=city,
        cuisine=cuisine,
        query=query,
        min_rating=min_rating,
        is_open=is_open,
        max_price_band=max_price_band,
        diet=diet,
        veg_type=veg_type,
        exclude_allergens=exclude_allergens,
        max_price=max_price,
        min_spice=min_spice,
        max_eta_minutes=max_eta_minutes,
    )
    return {"count": len(results), "restaurants": results}


@app.get("/api/restaurants/{restaurant_id}")
def restaurant_details(restaurant_id: str):
    restaurant = get_restaurant(restaurant_id)
    if not restaurant:
        raise HTTPException(status_code=404, detail="Restaurant not found")
    return restaurant


@app.get("/api/restaurants/{restaurant_id}/menu")
def restaurant_menu(
    restaurant_id: str,
    veg_type: Optional[str] = None,
    diet: Optional[str] = None,
    jain_friendly: Optional[bool] = None,
    max_price: Optional[int] = Query(None, ge=1),
    min_spice: Optional[int] = Query(None, ge=0, le=5),
    max_spice: Optional[int] = Query(None, ge=0, le=5),
    exclude_allergens: Optional[str] = None,
    max_eta_minutes: Optional[int] = Query(None, ge=1),
    query: Optional[str] = None,
):
    restaurant = get_restaurant(restaurant_id)
    if not restaurant:
        raise HTTPException(status_code=404, detail="Restaurant not found")

    menu = filter_menu_items(
        restaurant=restaurant,
        veg_type=veg_type,
        diet=diet,
        jain_friendly=jain_friendly,
        max_price=max_price,
        min_spice=min_spice,
        max_spice=max_spice,
        exclude_allergens=exclude_allergens,
        max_eta_minutes=max_eta_minutes,
        query=query,
    )
    return {
        "restaurant": restaurant,
        "count": len(menu),
        "menu": menu,
    }


class ChatRequest(BaseModel):
    message: str = Field(..., min_length=1)
    token: str = Field(..., min_length=1)
    history: list = Field(default_factory=list)


@app.post("/api/chat")
async def chat_endpoint(request: ChatRequest):
    """Route all chat requests through the authenticated Groq + MCP AI agent."""
    try:
        result = await chat_with_genie_detailed(
            message=request.message,
            token=request.token,
            history=request.history,
        )
        return result

    except HTTPException:
        raise
    except Exception:
        print("\n========== CHAT API ERROR ==========")
        traceback.print_exc()
        print("===================================\n")
        raise HTTPException(
            status_code=500,
            detail="Twiggy Genie encountered an internal error.",
        )


@app.post("/api/chat/stream")
async def chat_stream_endpoint(request: ChatRequest):
    """Stream tool-call events and final reply over Server-Sent Events (SSE)."""
    queue: asyncio.Queue = asyncio.Queue()

    async def on_event(evt: dict):
        await queue.put(evt)

    async def run_agent():
        try:
            result = await chat_with_genie_detailed(
                message=request.message,
                token=request.token,
                history=request.history,
                event_callback=on_event,
            )
            await queue.put({"type": "done", **result})
        except Exception as exc:
            print("Stream chat error:", exc)
            traceback.print_exc()
            await queue.put({
                "type": "error",
                "message": "Twiggy Genie encountered an internal error.",
            })

    async def event_generator():
        task = asyncio.create_task(run_agent())
        try:
            while True:
                evt = await queue.get()
                yield f"data: {json.dumps(evt, ensure_ascii=False)}\n\n"
                if evt.get("type") in {"done", "error"}:
                    break
        finally:
            if not task.done():
                task.cancel()

    return StreamingResponse(event_generator(), media_type="text/event-stream")

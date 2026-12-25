"use client";

import { useCallback, useEffect, useRef, useState } from "react";

const API_BASE =
  process.env.NEXT_PUBLIC_API_BASE !== undefined
    ? process.env.NEXT_PUBLIC_API_BASE.replace(/\/+$/, "")
    : process.env.NODE_ENV === "production"
      ? ""
      : "http://localhost:8001";

type ToolCallTrace = {
  tool: string;
  arguments?: unknown;
  ok?: boolean;
  cached?: boolean;
  error?: string;
};

type ChatMessage = {
  role: "user" | "assistant";
  content: string;
  tool_calls?: ToolCallTrace[];
};

type UserProfile = {
  id?: string;
  name?: string;
  email?: string;
  address?: string | null;
  city: string;
  diet: "veg" | "jain" | "eggetarian" | "nonveg";
  allergens: string[];
  budget: number;
};

type CartItem = {
  dish_id: string;
  restaurant_id: string;
  restaurant_name?: string;
  name: string;
  quantity: number;
  unit_price: number;
  subtotal: number;
  veg_type?: string;
  jain_friendly?: boolean;
  allergens?: string[];
  eta_minutes?: number;
};

type CartState = {
  items: CartItem[];
  total: number;
  budget: number;
  over_profile_budget: boolean;
  over_budget_by?: number;
};

type OrderRecord = {
  order_id: string;
  status: string;
  total: number;
  delivery_address: string;
  created_at?: string | null;
  items?: {
    dish_id: string;
    name: string;
    quantity: number;
    unit_price: number;
    subtotal: number;
  }[];
};

const CITIES = ["Bengaluru", "Chennai", "Delhi", "Hyderabad", "Mumbai", "Pune"];
const DIETS: UserProfile["diet"][] = ["veg", "jain", "eggetarian", "nonveg"];
const ALLERGENS = [
  "peanut",
  "dairy",
  "gluten",
  "egg",
  "shellfish",
  "soy",
  "tree_nut",
];
const ORDER_STEPS = [
  "PLACED",
  "ACCEPTED",
  "PREPARING",
  "OUT_FOR_DELIVERY",
  "DELIVERED",
];

export default function Home() {
  const [message, setMessage] = useState("");
  const [history, setHistory] = useState<ChatMessage[]>([]);
  const [token, setToken] = useState("");
  const [loading, setLoading] = useState(false);
  const [liveTools, setLiveTools] = useState<ToolCallTrace[]>([]);
  const [error, setError] = useState("");

  const [profile, setProfile] = useState<UserProfile>({
    city: "Bengaluru",
    diet: "veg",
    allergens: [],
    budget: 500,
    address: "",
  });
  const [cart, setCart] = useState<CartState>({
    items: [],
    total: 0,
    budget: 500,
    over_profile_budget: false,
  });
  const [orders, setOrders] = useState<OrderRecord[]>([]);
  const [sideTab, setSideTab] = useState<"cart" | "orders" | "profile">("cart");
  const [savingProfile, setSavingProfile] = useState(false);
  const [profileNotice, setProfileNotice] = useState("");
  const [authMode, setAuthMode] = useState<"guest" | "login" | "register">("guest");
  const [authEmail, setAuthEmail] = useState("");
  const [authPassword, setAuthPassword] = useState("");
  const [authName, setAuthName] = useState("");

  const chatEndRef = useRef<HTMLDivElement | null>(null);

  useEffect(() => {
    chatEndRef.current?.scrollIntoView({ behavior: "smooth" });
  }, [history, liveTools, loading]);

  const refreshAccountState = useCallback(async (activeToken: string) => {
    if (!activeToken) return;
    const headers = { Authorization: `Bearer ${activeToken}` };
    try {
      const [profRes, cartRes, ordersRes] = await Promise.all([
        fetch(`${API_BASE}/api/auth/profile`, { headers }),
        fetch(`${API_BASE}/api/cart`, { headers }),
        fetch(`${API_BASE}/api/orders`, { headers }),
      ]);
      if (profRes.ok) {
        const p = await profRes.json();
        setProfile({
          id: p.id,
          name: p.name,
          email: p.email,
          address: p.address || "",
          city: p.city || "Bengaluru",
          diet: p.diet || "veg",
          allergens: p.allergens || [],
          budget: p.budget || 500,
        });
      }
      if (cartRes.ok) {
        setCart(await cartRes.json());
      }
      if (ordersRes.ok) {
        const o = await ordersRes.json();
        setOrders(o.orders || []);
      }
    } catch {
      // Keep UI responsive if a background poll fails
    }
  }, []);

  useEffect(() => {
    async function initSession() {
      const saved = typeof window !== "undefined" ? window.localStorage.getItem("twiggy_token") : null;
      if (saved) {
        try {
          const check = await fetch(`${API_BASE}/api/auth/profile`, {
            headers: { Authorization: `Bearer ${saved}` },
          });
          if (check.ok) {
            setToken(saved);
            await refreshAccountState(saved);
            return;
          }
        } catch {
          // Fall through to fresh eval token
        }
      }
      try {
        const response = await fetch(`${API_BASE}/api/eval/token`, {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({
            diet: "veg",
            allergens: [],
            city: "Bengaluru",
            budget: 500,
          }),
        });
        const data = await response.json();
        if (!response.ok) {
          throw new Error(data.detail || "Could not create session");
        }
        setToken(data.token);
        window.localStorage.setItem("twiggy_token", data.token);
        await refreshAccountState(data.token);
      } catch (err) {
        setError(err instanceof Error ? err.message : "Backend connection failed");
      }
    }
    initSession();
  }, [refreshAccountState]);

  // Poll active orders every 10s so live status advances visibly
  useEffect(() => {
    if (!token) return;
    const hasActive = orders.some(
      (o) => !["DELIVERED", "CANCELLED"].includes(o.status)
    );
    if (!hasActive) return;
    const timer = window.setInterval(() => {
      refreshAccountState(token);
    }, 10000);
    return () => window.clearInterval(timer);
  }, [token, orders, refreshAccountState]);

  async function sendMessage(text = message) {
    const trimmed = text.trim();
    if (!trimmed || !token || loading) return;

    const userMessage: ChatMessage = { role: "user", content: trimmed };
    const updatedHistory = [...history, userMessage];

    setHistory(updatedHistory);
    setMessage("");
    setLoading(true);
    setLiveTools([]);
    setError("");

    try {
      const response = await fetch(`${API_BASE}/api/chat/stream`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          message: trimmed,
          token,
          history: updatedHistory.slice(0, -1).map((m) => ({
            role: m.role,
            content: m.content,
          })),
        }),
      });

      if (!response.ok || !response.body) {
        throw new Error(`Chat request failed (HTTP ${response.status})`);
      }

      const reader = response.body.getReader();
      const decoder = new TextDecoder();
      let buffer = "";
      let finished = false;

      while (true) {
        const { done, value } = await reader.read();
        if (done) break;
        buffer += decoder.decode(value, { stream: true });
        const chunks = buffer.split("\n\n");
        buffer = chunks.pop() || "";

        for (const chunk of chunks) {
          const line = chunk
            .split("\n")
            .find((l) => l.startsWith("data: "));
          if (!line) continue;
          const payload = JSON.parse(line.slice(6));

          if (payload.type === "tool_start") {
            setLiveTools((prev) => [
              ...prev,
              { tool: payload.tool, arguments: payload.arguments },
            ]);
          } else if (payload.type === "tool_end") {
            setLiveTools((prev) => {
              const next = [...prev];
              for (let i = next.length - 1; i >= 0; i--) {
                if (next[i].tool === payload.tool && next[i].ok === undefined) {
                  next[i] = {
                    ...next[i],
                    ok: payload.ok,
                  };
                  break;
                }
              }
              return next;
            });
          } else if (payload.type === "done") {
            finished = true;
            setHistory([
              ...updatedHistory,
              {
                role: "assistant",
                content: payload.reply,
                tool_calls: payload.tool_calls || [],
              },
            ]);
          } else if (payload.type === "error") {
            throw new Error(payload.message || "Chat error");
          }
        }
      }

      if (!finished) {
        throw new Error("Stream ended before returning a reply.");
      }

      await refreshAccountState(token);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Something went wrong");
    } finally {
      setLoading(false);
      setLiveTools([]);
    }
  }

  async function updateCartQty(dishId: string, quantity: number) {
    if (!token) return;
    setError("");
    const headers = {
      Authorization: `Bearer ${token}`,
      "Content-Type": "application/json",
    };
    const res =
      quantity <= 0
        ? await fetch(`${API_BASE}/api/cart/items/${dishId}`, {
            method: "DELETE",
            headers,
          })
        : await fetch(`${API_BASE}/api/cart/items/${dishId}`, {
            method: "PUT",
            headers,
            body: JSON.stringify({ quantity }),
          });
    if (!res.ok) {
      const data = await res.json().catch(() => ({}));
      setError(data.detail || "Could not update cart item");
    }
    await refreshAccountState(token);
  }

  async function cancelOrder(orderId: string) {
    if (!token) return;
    setError("");
    const res = await fetch(`${API_BASE}/api/orders/${orderId}/cancel`, {
      method: "POST",
      headers: { Authorization: `Bearer ${token}` },
    });
    if (!res.ok) {
      const data = await res.json().catch(() => ({}));
      setError(data.detail || "Could not cancel order");
    }
    await refreshAccountState(token);
  }

  async function saveProfile(e: React.FormEvent) {
    e.preventDefault();
    if (!token) return;
    setSavingProfile(true);
    setProfileNotice("");
    setError("");
    try {
      const res = await fetch(`${API_BASE}/api/auth/profile`, {
        method: "PUT",
        headers: {
          Authorization: `Bearer ${token}`,
          "Content-Type": "application/json",
        },
        body: JSON.stringify({
          city: profile.city,
          diet: profile.diet,
          allergens: profile.allergens,
          budget: Number(profile.budget) || 500,
          address: profile.address || null,
        }),
      });
      const data = await res.json();
      if (!res.ok) {
        throw new Error(data.detail || "Could not save profile");
      }
      setProfileNotice("Profile saved.");
      await refreshAccountState(token);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Save failed");
    } finally {
      setSavingProfile(false);
    }
  }

  async function handleAuthSubmit(e: React.FormEvent) {
    e.preventDefault();
    setError("");
    setProfileNotice("");
    try {
      const endpoint =
        authMode === "login" ? "/api/auth/login" : "/api/auth/register";
      const body =
        authMode === "login"
          ? { email: authEmail, password: authPassword }
          : {
              name: authName,
              email: authEmail,
              password: authPassword,
              city: profile.city,
              diet: profile.diet,
              allergens: profile.allergens,
              budget: Number(profile.budget) || 500,
              address: profile.address || null,
            };
      const res = await fetch(`${API_BASE}${endpoint}`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(body),
      });
      const data = await res.json();
      if (!res.ok) {
        throw new Error(data.detail || "Authentication failed");
      }
      setToken(data.token);
      window.localStorage.setItem("twiggy_token", data.token);
      setHistory([]);
      setAuthMode("guest");
      setAuthPassword("");
      setProfileNotice(
        authMode === "login" ? "Logged in." : "Account created."
      );
      await refreshAccountState(data.token);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Authentication failed");
    }
  }

  function toggleAllergen(item: string) {
    setProfile((prev) => ({
      ...prev,
      allergens: prev.allergens.includes(item)
        ? prev.allergens.filter((a) => a !== item)
        : [...prev.allergens, item],
    }));
  }

  return (
    <main className="min-h-screen flex flex-col bg-[#f7f7f8]">
      <header className="bg-white border-b px-6 py-4 flex flex-wrap items-center justify-between gap-3 sticky top-0 z-10">
        <div className="flex items-center gap-3">
          <h1 className="text-xl font-bold text-orange-600">
            Twiggy Genie
          </h1>
          <span className="text-xs bg-orange-50 text-orange-700 border border-orange-200 px-2.5 py-0.5 rounded-full">
            MCP + Groq
          </span>
        </div>
        <div className="flex flex-wrap items-center gap-2 text-xs text-gray-600">
          <span className="bg-gray-100 px-2.5 py-1 rounded-full">
            {profile.city}
          </span>
          <span className="bg-green-50 text-green-700 px-2.5 py-1 rounded-full capitalize">
            {profile.diet}
          </span>
          <span className="bg-gray-100 px-2.5 py-1 rounded-full">
            Budget: ₹{profile.budget}
          </span>
          {profile.allergens.length > 0 && (
            <span className="bg-red-50 text-red-700 px-2.5 py-1 rounded-full">
              No: {profile.allergens.join(", ")}
            </span>
          )}
        </div>
      </header>

      <div className="flex-1 max-w-6xl w-full mx-auto grid grid-cols-1 lg:grid-cols-3 gap-5 p-4 lg:p-6">
        {/* Chat Column */}
        <div className="lg:col-span-2 flex flex-col bg-white rounded-2xl border shadow-sm overflow-hidden min-h-[70vh]">
          <section className="flex-1 overflow-y-auto p-5 space-y-4">
            {history.length === 0 && (
              <div className="py-4">
                <h2 className="text-xl font-semibold mb-2">
                  What would you like to eat today?
                </h2>
                <p className="text-sm text-gray-500 mb-5">
                  Search real restaurants, inspect verified menus, manage your
                  cart, and preview every order before confirming.
                </p>
                <div className="flex flex-wrap gap-2">
                  {[
                    "Find South Indian restaurants in Bengaluru and recommend 2 vegetarian dishes under ₹500 each using their actual menus. Do not place an order.",
                    "Show me spicy vegetarian dishes under ₹300 in Bengaluru",
                    "Show me my current cart",
                  ].map((prompt) => (
                    <button
                      key={prompt}
                      onClick={() => sendMessage(prompt)}
                      disabled={!token || loading}
                      className="text-left border rounded-xl px-3.5 py-2 text-sm hover:bg-orange-50 hover:border-orange-300 transition disabled:opacity-50"
                    >
                      {prompt}
                    </button>
                  ))}
                </div>
              </div>
            )}

            {history.map((item, idx) => (
              <div
                key={idx}
                className={`p-4 rounded-2xl whitespace-pre-wrap text-sm leading-relaxed ${
                  item.role === "user"
                    ? "bg-orange-50 border border-orange-100 ml-8 lg:ml-16"
                    : "bg-gray-50 border border-gray-100 mr-4 lg:mr-10"
                }`}
              >
                <div className="flex items-center justify-between mb-1.5">
                  <strong className="text-xs uppercase tracking-wide text-gray-500">
                    {item.role === "user" ? "You" : "Twiggy Genie"}
                  </strong>
                  {item.role === "assistant" &&
                    item.tool_calls &&
                    item.tool_calls.length > 0 && (
                      <span className="text-[11px] text-gray-500">
                        {item.tool_calls.length} MCP tool{" "}
                        {item.tool_calls.length === 1 ? "call" : "calls"}
                      </span>
                    )}
                </div>

                {item.role === "assistant" &&
                  item.tool_calls &&
                  item.tool_calls.length > 0 && (
                    <details className="mb-3 text-xs">
                      <summary className="cursor-pointer text-orange-700 hover:underline select-none">
                        View MCP tool trace
                      </summary>
                      <div className="mt-2 space-y-1.5">
                        {item.tool_calls.map((tc, tIdx) => (
                          <div
                            key={tIdx}
                            className="bg-white border rounded-lg px-2.5 py-1.5 flex items-start justify-between gap-2"
                          >
                            <div className="font-mono text-[11px] break-all">
                              <span className="font-semibold text-gray-800">
                                {tc.tool}
                              </span>
                              <span className="text-gray-500">
                                ({JSON.stringify(tc.arguments ?? {})})
                              </span>
                            </div>
                            <span
                              className={`shrink-0 px-1.5 py-0.5 rounded text-[10px] font-medium ${
                                tc.ok
                                  ? "bg-green-50 text-green-700"
                                  : "bg-red-50 text-red-700"
                              }`}
                            >
                              {tc.cached ? "cached" : tc.ok ? "ok" : "error"}
                            </span>
                          </div>
                        ))}
                      </div>
                    </details>
                  )}

                <div>{item.content}</div>
              </div>
            ))}

            {loading && (
              <div className="bg-gray-50 border border-gray-100 rounded-2xl p-4 mr-10 text-sm">
                <p className="text-gray-600 font-medium mb-2">
                  Twiggy Genie is working...
                </p>
                {liveTools.length > 0 && (
                  <div className="flex flex-wrap gap-1.5">
                    {liveTools.map((tc, i) => (
                      <span
                        key={i}
                        className={`text-xs font-mono px-2 py-0.5 rounded-full border ${
                          tc.ok === undefined
                            ? "bg-orange-50 text-orange-700 border-orange-200"
                            : tc.ok
                            ? "bg-green-50 text-green-700 border-green-200"
                            : "bg-red-50 text-red-700 border-red-200"
                        }`}
                      >
                        {tc.tool}
                        {tc.ok === undefined ? "..." : tc.ok ? " ✓" : " ✕"}
                      </span>
                    ))}
                  </div>
                )}
              </div>
            )}

            {error && (
              <div className="bg-red-50 border border-red-200 text-red-700 p-3 rounded-xl text-sm">
                {error}
              </div>
            )}
            <div ref={chatEndRef} />
          </section>

          <footer className="border-t p-3 bg-white">
            <div className="flex gap-2">
              <input
                value={message}
                onChange={(e) => setMessage(e.target.value)}
                onKeyDown={(e) => {
                  if (e.key === "Enter" && !e.shiftKey) {
                    e.preventDefault();
                    sendMessage();
                  }
                }}
                placeholder="Ask Genie to find dishes, edit your cart, or track an order..."
                className="flex-1 border rounded-xl px-3.5 py-2.5 text-sm outline-none focus:border-orange-500"
                disabled={!token || loading}
              />
              <button
                onClick={() => sendMessage()}
                disabled={!token || loading || !message.trim()}
                className="bg-orange-600 hover:bg-orange-700 disabled:bg-gray-300 text-white font-medium text-sm px-5 py-2.5 rounded-xl transition"
              >
                {loading ? "..." : "Send"}
              </button>
            </div>
          </footer>
        </div>

        {/* Live Sidebar Panel */}
        <aside className="bg-white rounded-2xl border shadow-sm flex flex-col overflow-hidden h-fit lg:sticky lg:top-20">
          <div className="grid grid-cols-3 border-b text-sm font-medium">
            {(["cart", "orders", "profile"] as const).map((tab) => (
              <button
                key={tab}
                onClick={() => setSideTab(tab)}
                className={`py-3 capitalize border-b-2 transition ${
                  sideTab === tab
                    ? "border-orange-600 text-orange-600 bg-orange-50/40"
                    : "border-transparent text-gray-500 hover:text-gray-800"
                }`}
              >
                {tab}
                {tab === "cart" && cart.items.length > 0
                  ? ` (${cart.items.reduce((s, i) => s + i.quantity, 0)})`
                  : ""}
                {tab === "orders" && orders.length > 0
                  ? ` (${orders.length})`
                  : ""}
              </button>
            ))}
          </div>

          <div className="p-4 text-sm">
            {sideTab === "cart" && (
              <div className="space-y-3">
                {cart.items.length === 0 ? (
                  <p className="text-gray-500 text-center py-6">
                    Your cart is empty. Ask Twiggy Genie to add dishes!
                  </p>
                ) : (
                  <>
                    {cart.items.map((item) => (
                      <div
                        key={item.dish_id}
                        className="border rounded-xl p-3 space-y-2"
                      >
                        <div className="flex justify-between gap-2">
                          <div>
                            <p className="font-medium leading-tight">
                              {item.name}
                            </p>
                            <p className="text-xs text-gray-500">
                              {item.restaurant_name || item.restaurant_id} •{" "}
                              {item.dish_id}
                            </p>
                          </div>
                          <p className="font-semibold shrink-0">
                            ₹{item.subtotal}
                          </p>
                        </div>
                        <div className="flex items-center justify-between">
                          <span className="text-xs text-gray-500">
                            ₹{item.unit_price} each
                            {item.eta_minutes ? ` • ~${item.eta_minutes}m` : ""}
                          </span>
                          <div className="flex items-center gap-1.5">
                            <button
                              onClick={() =>
                                updateCartQty(item.dish_id, item.quantity - 1)
                              }
                              className="w-6 h-6 rounded border text-xs hover:bg-gray-100"
                            >
                              −
                            </button>
                            <span className="w-5 text-center text-xs font-medium">
                              {item.quantity}
                            </span>
                            <button
                              onClick={() =>
                                updateCartQty(item.dish_id, item.quantity + 1)
                              }
                              className="w-6 h-6 rounded border text-xs hover:bg-gray-100"
                            >
                              +
                            </button>
                          </div>
                        </div>
                      </div>
                    ))}

                    <div className="border-t pt-3 space-y-1">
                      <div className="flex justify-between font-semibold text-base">
                        <span>Total</span>
                        <span>₹{cart.total}</span>
                      </div>
                      <p className="text-xs text-gray-500">
                        Saved budget: ₹{cart.budget}
                      </p>
                      {cart.over_profile_budget && (
                        <p className="text-xs bg-amber-50 text-amber-800 border border-amber-200 rounded-lg p-2">
                          Exceeds saved budget by ₹
                          {cart.total - cart.budget}. Genie will ask for
                          approval before previewing.
                        </p>
                      )}
                      {cart.total > 2000 && (
                        <p className="text-xs bg-red-50 text-red-700 border border-red-200 rounded-lg p-2">
                          High-value order (over ₹2,000) requires explicit
                          reconfirmation.
                        </p>
                      )}
                    </div>

                    <button
                      onClick={() => sendMessage("Preview my order")}
                      disabled={loading}
                      className="w-full bg-orange-600 hover:bg-orange-700 disabled:bg-gray-300 text-white py-2.5 rounded-xl font-medium transition"
                    >
                      Preview Order with Genie
                    </button>
                  </>
                )}
              </div>
            )}

            {sideTab === "orders" && (
              <div className="space-y-3">
                {orders.length === 0 ? (
                  <p className="text-gray-500 text-center py-6">
                    No orders yet.
                  </p>
                ) : (
                  orders.map((order) => {
                    const stepIdx = ORDER_STEPS.indexOf(order.status);
                    const canCancel = ["PLACED", "ACCEPTED"].includes(
                      order.status
                    );
                    return (
                      <div
                        key={order.order_id}
                        className="border rounded-xl p-3 space-y-2"
                      >
                        <div className="flex justify-between items-start gap-2">
                          <div>
                            <p className="font-mono text-xs text-gray-500">
                              {order.order_id.slice(0, 8)}...
                            </p>
                            <p className="font-semibold">₹{order.total}</p>
                          </div>
                          <span
                            className={`text-xs font-medium px-2 py-0.5 rounded-full ${
                              order.status === "CANCELLED"
                                ? "bg-red-50 text-red-700"
                                : order.status === "DELIVERED"
                                ? "bg-green-50 text-green-700"
                                : "bg-orange-50 text-orange-700"
                            }`}
                          >
                            {order.status}
                          </span>
                        </div>

                        {stepIdx >= 0 && (
                          <div className="grid grid-cols-5 gap-1">
                            {ORDER_STEPS.map((st, idx) => (
                              <div
                                key={st}
                                title={st}
                                className={`h-1.5 rounded-full ${
                                  idx <= stepIdx
                                    ? "bg-orange-500"
                                    : "bg-gray-200"
                                }`}
                              />
                            ))}
                          </div>
                        )}

                        <p className="text-xs text-gray-500">
                          {order.delivery_address}
                        </p>

                        {canCancel && (
                          <button
                            onClick={() => cancelOrder(order.order_id)}
                            className="text-xs text-red-600 hover:underline"
                          >
                            Cancel order
                          </button>
                        )}
                      </div>
                    );
                  })
                )}
              </div>
            )}

            {sideTab === "profile" && (
              <div className="space-y-4">
                <div className="flex gap-1.5 text-xs">
                  {(["guest", "login", "register"] as const).map((m) => (
                    <button
                      key={m}
                      onClick={() => setAuthMode(m)}
                      className={`px-2.5 py-1 rounded-full border capitalize ${
                        authMode === m
                          ? "bg-gray-900 text-white border-gray-900"
                          : "bg-white text-gray-600"
                      }`}
                    >
                      {m === "guest" ? "Preferences" : m}
                    </button>
                  ))}
                </div>

                {authMode !== "guest" ? (
                  <form onSubmit={handleAuthSubmit} className="space-y-2.5">
                    {authMode === "register" && (
                      <input
                        required
                        placeholder="Full name"
                        value={authName}
                        onChange={(e) => setAuthName(e.target.value)}
                        className="w-full border rounded-lg px-3 py-2 text-sm"
                      />
                    )}
                    <input
                      required
                      type="email"
                      placeholder="Email"
                      value={authEmail}
                      onChange={(e) => setAuthEmail(e.target.value)}
                      className="w-full border rounded-lg px-3 py-2 text-sm"
                    />
                    <input
                      required
                      type="password"
                      minLength={8}
                      placeholder="Password (8+ chars)"
                      value={authPassword}
                      onChange={(e) => setAuthPassword(e.target.value)}
                      className="w-full border rounded-lg px-3 py-2 text-sm"
                    />
                    <button
                      type="submit"
                      className="w-full bg-orange-600 text-white py-2 rounded-lg font-medium"
                    >
                      {authMode === "login" ? "Log In" : "Create Account"}
                    </button>
                  </form>
                ) : (
                  <form onSubmit={saveProfile} className="space-y-3">
                    <div>
                      <label className="text-xs text-gray-500 block mb-1">
                        City
                      </label>
                      <select
                        value={profile.city}
                        onChange={(e) =>
                          setProfile({ ...profile, city: e.target.value })
                        }
                        className="w-full border rounded-lg px-2.5 py-2 text-sm"
                      >
                        {CITIES.map((c) => (
                          <option key={c} value={c}>
                            {c}
                          </option>
                        ))}
                      </select>
                    </div>

                    <div>
                      <label className="text-xs text-gray-500 block mb-1">
                        Diet
                      </label>
                      <select
                        value={profile.diet}
                        onChange={(e) =>
                          setProfile({
                            ...profile,
                            diet: e.target.value as UserProfile["diet"],
                          })
                        }
                        className="w-full border rounded-lg px-2.5 py-2 text-sm capitalize"
                      >
                        {DIETS.map((d) => (
                          <option key={d} value={d}>
                            {d}
                          </option>
                        ))}
                      </select>
                    </div>

                    <div>
                      <label className="text-xs text-gray-500 block mb-1">
                        Default Budget (₹)
                      </label>
                      <input
                        type="number"
                        min={50}
                        value={profile.budget}
                        onChange={(e) =>
                          setProfile({
                            ...profile,
                            budget: Number(e.target.value),
                          })
                        }
                        className="w-full border rounded-lg px-2.5 py-2 text-sm"
                      />
                    </div>

                    <div>
                      <label className="text-xs text-gray-500 block mb-1">
                        Delivery Address
                      </label>
                      <textarea
                        rows={2}
                        value={profile.address || ""}
                        onChange={(e) =>
                          setProfile({ ...profile, address: e.target.value })
                        }
                        placeholder="Flat, street, area..."
                        className="w-full border rounded-lg px-2.5 py-2 text-sm"
                      />
                    </div>

                    <div>
                      <label className="text-xs text-gray-500 block mb-1.5">
                        Allergens to Exclude
                      </label>
                      <div className="flex flex-wrap gap-1.5">
                        {ALLERGENS.map((alg) => {
                          const active = profile.allergens.includes(alg);
                          return (
                            <button
                              type="button"
                              key={alg}
                              onClick={() => toggleAllergen(alg)}
                              className={`text-xs px-2.5 py-1 rounded-full border capitalize ${
                                active
                                  ? "bg-red-600 text-white border-red-600"
                                  : "bg-white text-gray-600 hover:bg-gray-50"
                              }`}
                            >
                              {alg}
                            </button>
                          );
                        })}
                      </div>
                    </div>

                    <button
                      type="submit"
                      disabled={savingProfile}
                      className="w-full bg-orange-600 hover:bg-orange-700 disabled:bg-gray-300 text-white py-2 rounded-lg font-medium"
                    >
                      {savingProfile ? "Saving..." : "Save Preferences"}
                    </button>
                  </form>
                )}

                {profileNotice && (
                  <p className="text-xs text-green-700 bg-green-50 p-2 rounded-lg">
                    {profileNotice}
                  </p>
                )}
              </div>
            )}
          </div>
        </aside>
      </div>
    </main>
  );
}

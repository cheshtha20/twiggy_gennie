"use client";

import { useCallback, useEffect, useRef, useState } from "react";
import { AuthView } from "@/components/AuthView";
import { CartPanel } from "@/components/CartPanel";
import { ToolTrace } from "@/components/ToolTrace";
import {
  cancelOrder,
  clearCart,
  fetchCart,
  fetchOrders,
  fetchProfile,
  placeOrder,
  previewOrder,
  streamGenieChat,
  subscribeOrderEvents,
  updateCartItemQty,
} from "@/lib/api";
import type {
  CartState,
  ChatBubble,
  OrderPreview,
  OrderRecord,
  ToolTraceEntry,
  UserProfile,
} from "@/lib/types";
import { Flame, LogOut, Package, RotateCcw, Send, ShieldCheck } from "lucide-react";

const STATUS_BADGE: Record<OrderRecord["status"], string> = {
  PLACED: "bg-blue-500/20 text-blue-300 border-blue-500/40",
  ACCEPTED: "bg-indigo-500/20 text-indigo-300 border-indigo-500/40",
  PREPARING: "bg-amber-500/20 text-amber-300 border-amber-500/40",
  OUT_FOR_DELIVERY: "bg-purple-500/20 text-purple-300 border-purple-500/40",
  DELIVERED: "bg-emerald-500/20 text-emerald-300 border-emerald-500/40",
  CANCELLED: "bg-red-500/20 text-red-300 border-red-500/40",
};

const QUICK_PROMPTS = [
  "order something spicy under 300 that arrives in 30 minutes",
  "get me a light jain lunch",
  "something nice",
  "make it two",
  "haan",
];

export default function HomePage() {
  const [token, setToken] = useState<string | null>(null);
  const [user, setUser] = useState<UserProfile | null>(null);
  const [cart, setCart] = useState<CartState | null>(null);
  const [preview, setPreview] = useState<OrderPreview | null>(null);
  const [highValueAck, setHighValueAck] = useState(false);
  const [orders, setOrders] = useState<OrderRecord[]>([]);
  const [sessionId, setSessionId] = useState<string | null>(null);
  const [messages, setMessages] = useState<ChatBubble[]>([]);
  const [input, setInput] = useState("");
  const [streaming, setStreaming] = useState(false);
  const [busyCart, setBusyCart] = useState(false);
  const [statusError, setStatusError] = useState<string | null>(null);
  const bottomRef = useRef<HTMLDivElement | null>(null);

  // Restore saved token on reload
  useEffect(() => {
    const saved = window.localStorage.getItem("twiggy_token");
    if (!saved) return;
    fetchProfile(saved)
      .then((res) => {
        setToken(saved);
        setUser(res.user);
      })
      .catch(() => window.localStorage.removeItem("twiggy_token"));
  }, []);

  const refreshData = useCallback(async (tok: string) => {
    try {
      const [c, o] = await Promise.all([fetchCart(tok), fetchOrders(tok)]);
      setCart(c);
      setOrders(o.orders);
    } catch {
      // ignore transient errors
    }
  }, []);

  useEffect(() => {
    if (token) refreshData(token);
  }, [token, refreshData]);

  // Live SSE updates for the most recent active order (G3)
  useEffect(() => {
    if (!token) return;
    const active = orders.find((o) => !["DELIVERED", "CANCELLED"].includes(o.status));
    if (!active) return;
    const ctrl = new AbortController();
    subscribeOrderEvents(
      token,
      active.order_id,
      (updated) => {
        setOrders((prev) => prev.map((o) => (o.order_id === updated.order_id ? updated : o)));
      },
      ctrl.signal
    ).catch(() => {});
    return () => ctrl.abort();
  }, [token, orders.map((o) => `${o.order_id}:${o.status}`).join("|")]);

  useEffect(() => {
    bottomRef.current?.scrollIntoView({ behavior: "smooth" });
  }, [messages, streaming]);

  const handleAuth = (tok: string, profile: UserProfile) => {
    window.localStorage.setItem("twiggy_token", tok);
    setToken(tok);
    setUser(profile);
  };

  const handleLogout = () => {
    window.localStorage.removeItem("twiggy_token");
    setToken(null);
    setUser(null);
    setCart(null);
    setPreview(null);
    setOrders([]);
    setMessages([]);
    setSessionId(null);
  };

  const sendMessage = async (textOverride?: string) => {
    if (!token || streaming) return;
    const text = (textOverride ?? input).trim();
    if (!text) return;
    setInput("");
    setStatusError(null);

    const userBubble: ChatBubble = { id: `u-${Date.now()}`, role: "user", content: text };
    const assistantId = `a-${Date.now()}`;
    const trace: ToolTraceEntry[] = [];
    setMessages((prev) => [...prev, userBubble, { id: assistantId, role: "assistant", content: "Thinking...", trace: [] }]);
    setStreaming(true);

    try {
      await streamGenieChat(token, text, sessionId, (evt) => {
        const type = evt.type as string;
        if (type === "session" && typeof evt.session_id === "string") {
          setSessionId(evt.session_id);
        } else if (type === "tool_call") {
          trace.push({ name: String(evt.name), arguments: (evt.arguments as Record<string, unknown>) || {} });
          setMessages((prev) =>
            prev.map((m) => (m.id === assistantId ? { ...m, trace: [...trace] } : m))
          );
        } else if (type === "tool_result") {
          const idx = trace.findIndex((t) => t.name === evt.name && t.result === undefined);
          const updatedEntry: ToolTraceEntry = {
            name: String(evt.name),
            arguments: (evt.arguments as Record<string, unknown>) || {},
            is_error: Boolean(evt.is_error),
            result: evt.result,
          };
          if (idx >= 0) trace[idx] = updatedEntry;
          else trace.push(updatedEntry);
          setMessages((prev) =>
            prev.map((m) => (m.id === assistantId ? { ...m, trace: [...trace] } : m))
          );
        } else if (type === "preview" && evt.preview) {
          const p = evt.preview as OrderPreview;
          setPreview(p);
          setHighValueAck(false);
          setMessages((prev) => prev.map((m) => (m.id === assistantId ? { ...m, preview: p } : m)));
        } else if (type === "order" && evt.order) {
          const o = evt.order as OrderRecord;
          setPreview(null);
          setHighValueAck(false);
          setMessages((prev) => prev.map((m) => (m.id === assistantId ? { ...m, order: o } : m)));
        } else if (type === "delta" && typeof evt.content === "string") {
          setMessages((prev) =>
            prev.map((m) => (m.id === assistantId ? { ...m, content: evt.content as string } : m))
          );
        } else if (type === "error" && typeof evt.error === "string") {
          setMessages((prev) =>
            prev.map((m) => (m.id === assistantId ? { ...m, content: evt.error as string } : m))
          );
        }
      });
      await refreshData(token);
    } catch (err) {
      setStatusError(err instanceof Error ? err.message : "Failed to send message");
      setMessages((prev) => prev.filter((m) => m.id !== assistantId));
    } finally {
      setStreaming(false);
    }
  };

  const handleUpdateQty = async (dishId: string, qty: number) => {
    if (!token) return;
    setBusyCart(true);
    setStatusError(null);
    try {
      const updated = await updateCartItemQty(token, dishId, qty);
      setCart(updated);
      setPreview(null);
      setHighValueAck(false);
    } catch (err) {
      setStatusError(err instanceof Error ? err.message : "Cart update failed");
    } finally {
      setBusyCart(false);
    }
  };

  const handleClearCart = async () => {
    if (!token) return;
    setBusyCart(true);
    try {
      setCart(await clearCart(token));
      setPreview(null);
      setHighValueAck(false);
    } finally {
      setBusyCart(false);
    }
  };

  const handlePreview = async () => {
    if (!token) return;
    setBusyCart(true);
    setStatusError(null);
    try {
      const p = await previewOrder(token);
      setPreview(p);
      setHighValueAck(false);
    } catch (err) {
      setStatusError(err instanceof Error ? err.message : "Preview failed");
    } finally {
      setBusyCart(false);
    }
  };

  const handlePlace = async (confirmationId: string, confirmHighValue: boolean) => {
    if (!token) return;
    setBusyCart(true);
    setStatusError(null);
    try {
      const placed = await placeOrder(token, confirmationId, confirmHighValue);
      setPreview(null);
      setHighValueAck(false);
      await refreshData(token);
      setMessages((prev) => [
        ...prev,
        { id: `o-${Date.now()}`, role: "assistant", content: `Order ${placed.order_code} placed!`, order: placed },
      ]);
    } catch (err) {
      setStatusError(err instanceof Error ? err.message : "Order placement failed");
    } finally {
      setBusyCart(false);
    }
  };

  const handleCancelOrder = async (orderId: string) => {
    if (!token) return;
    setStatusError(null);
    try {
      const updated = await cancelOrder(token, orderId);
      setOrders((prev) => prev.map((o) => (o.order_id === updated.order_id ? updated : o)));
    } catch (err) {
      setStatusError(err instanceof Error ? err.message : "Cancel failed");
    }
  };

  if (!token || !user) {
    return <AuthView onAuthenticated={handleAuth} />;
  }

  return (
    <div className="h-screen flex bg-[#0b0d12] text-zinc-100 overflow-hidden">
      {/* Left sidebar: Profile & Live Orders */}
      <aside className="w-72 shrink-0 border-r border-white/10 bg-[#10131b] flex flex-col">
        <div className="px-4 py-3.5 border-b border-white/10 flex items-center justify-between">
          <div className="flex items-center gap-2">
            <Flame className="h-5 w-5 text-brand-500" />
            <span className="font-bold tracking-tight">Twiggy Genie</span>
          </div>
          <button
            type="button"
            onClick={handleLogout}
            className="text-zinc-500 hover:text-zinc-200"
            title="Sign out"
          >
            <LogOut className="h-4 w-4" />
          </button>
        </div>

        <div className="p-4 border-b border-white/10 space-y-2">
          <div className="text-sm font-semibold truncate">{user.full_name || user.email}</div>
          <div className="flex flex-wrap gap-1.5 text-[11px]">
            <span className="rounded-full bg-brand-600/20 text-brand-300 border border-brand-500/30 px-2 py-0.5">
              {user.city}
            </span>
            <span className="rounded-full bg-emerald-600/20 text-emerald-300 border border-emerald-500/30 px-2 py-0.5 uppercase">
              {user.diet}
            </span>
            {user.budget && (
              <span className="rounded-full bg-white/5 text-zinc-300 border border-white/10 px-2 py-0.5">
                ₹{user.budget}
              </span>
            )}
          </div>
          {user.allergens.length > 0 && (
            <p className="text-[11px] text-red-300">
              Allergens: {user.allergens.join(", ")}
            </p>
          )}
          <button
            type="button"
            onClick={() => {
              setSessionId(null);
              setMessages([]);
            }}
            className="w-full mt-1 flex items-center justify-center gap-1.5 rounded-lg border border-white/10 bg-white/5 hover:bg-white/10 py-1.5 text-xs transition"
          >
            <RotateCcw className="h-3.5 w-3.5" /> New Chat
          </button>
        </div>

        <div className="flex-1 overflow-y-auto p-4 space-y-2.5">
          <div className="flex items-center gap-1.5 text-[11px] uppercase tracking-wider text-zinc-400">
            <Package className="h-3.5 w-3.5" /> Recent Orders
          </div>
          {orders.length === 0 ? (
            <p className="text-xs text-zinc-500">No orders yet.</p>
          ) : (
            orders.map((o) => (
              <div key={o.order_id} className="rounded-xl border border-white/10 bg-black/25 p-2.5 space-y-1.5">
                <div className="flex items-center justify-between gap-2">
                  <span className="font-mono text-xs font-semibold">{o.order_code}</span>
                  <span className={`text-[10px] border rounded-full px-2 py-0.5 ${STATUS_BADGE[o.status]}`}>
                    {o.status}
                  </span>
                </div>
                <p className="text-xs text-zinc-300 truncate">{o.restaurant?.name || o.restaurant?.id}</p>
                <div className="flex items-center justify-between text-[11px] text-zinc-400">
                  <span>₹{o.total}</span>
                  <span>ETA {o.eta_minutes}m</span>
                </div>
                {o.cancellable && (
                  <button
                    type="button"
                    onClick={() => handleCancelOrder(o.order_id)}
                    className="w-full rounded-lg border border-red-500/30 bg-red-500/10 hover:bg-red-500/20 py-1 text-[11px] text-red-300 transition"
                  >
                    Cancel order
                  </button>
                )}
              </div>
            ))
          )}
        </div>
      </aside>

      {/* Center: Streaming Chat + Collapsible Tool Trace */}
      <main className="flex-1 flex flex-col min-w-0">
        <header className="px-5 py-3 border-b border-white/10 flex items-center justify-between bg-[#0d1017]">
          <div>
            <h2 className="text-sm font-semibold">Chat with Genie</h2>
            <p className="text-[11px] text-zinc-400">Calls /mcp with your user token · English &amp; Hinglish supported</p>
          </div>
          <div className="flex items-center gap-1.5 text-[11px] text-emerald-400">
            <ShieldCheck className="h-4 w-4" /> Guardrails active
          </div>
        </header>

        <div className="flex-1 overflow-y-auto px-5 py-4 space-y-4">
          {messages.length === 0 && (
            <div className="max-w-lg mx-auto mt-16 text-center space-y-4">
              <div className="h-14 w-14 mx-auto rounded-2xl bg-brand-600/20 border border-brand-500/40 flex items-center justify-center text-brand-500">
                <Flame className="h-7 w-7" />
              </div>
              <h3 className="text-lg font-bold">What are you craving in {user.city}?</h3>
              <p className="text-xs text-zinc-400">
                Genie enforces your {user.diet} diet, blocks allergens, never sends restaurant descriptions to the LLM,
                and waits for your explicit yes before placing any order.
              </p>
              <div className="flex flex-wrap justify-center gap-2 pt-2">
                {QUICK_PROMPTS.map((q) => (
                  <button
                    key={q}
                    type="button"
                    onClick={() => sendMessage(q)}
                    className="rounded-full border border-white/10 bg-white/5 hover:bg-brand-600/20 hover:border-brand-500/40 px-3 py-1.5 text-xs text-zinc-300 transition"
                  >
                    {q}
                  </button>
                ))}
              </div>
            </div>
          )}

          {messages.map((m) => (
            <div key={m.id} className={`flex ${m.role === "user" ? "justify-end" : "justify-start"}`}>
              <div className={`max-w-[78%] ${m.role === "user" ? "" : "w-full max-w-2xl"}`}>
                {m.role === "assistant" && m.trace && m.trace.length > 0 && <ToolTrace trace={m.trace} />}
                <div
                  className={`rounded-2xl px-4 py-2.5 text-sm whitespace-pre-wrap leading-relaxed ${
                    m.role === "user"
                      ? "bg-brand-600 text-white rounded-br-sm"
                      : "bg-white/5 border border-white/10 text-zinc-100 rounded-bl-sm"
                  }`}
                >
                  {m.content}
                </div>
                {m.preview && (
                  <div className="mt-2 rounded-xl border border-brand-500/40 bg-brand-500/10 p-3 text-xs space-y-1">
                    <div className="font-semibold text-brand-300">
                      Order preview ready — ₹{m.preview.total} ({m.preview.eta_minutes} min ETA)
                    </div>
                    <p className="text-zinc-300">Reply &ldquo;yes&rdquo; or &ldquo;haan&rdquo; to confirm.</p>
                    {m.preview.requires_high_value_confirm && (
                      <p className="text-red-300 font-medium">
                        High-value (&gt; ₹2,000): Genie will ask for a second confirmation.
                      </p>
                    )}
                  </div>
                )}
                {m.order && (
                  <div className="mt-2 rounded-xl border border-emerald-500/40 bg-emerald-500/10 p-3 text-xs flex items-center justify-between">
                    <span className="font-semibold text-emerald-300">
                      Placed {m.order.order_code} · ₹{m.order.total}
                    </span>
                    <span className="font-mono text-emerald-200">{m.order.status}</span>
                  </div>
                )}
              </div>
            </div>
          ))}
          <div ref={bottomRef} />
        </div>

        {statusError && (
          <div className="mx-5 mb-2 rounded-xl border border-red-500/40 bg-red-500/10 px-3 py-2 text-xs text-red-200">
            {statusError}
          </div>
        )}

        <form
          onSubmit={(e) => {
            e.preventDefault();
            sendMessage();
          }}
          className="p-4 border-t border-white/10 bg-[#0d1017] flex items-center gap-2"
        >
          <input
            type="text"
            value={input}
            onChange={(e) => setInput(e.target.value)}
            placeholder='Try: "spicy veg under 300" or "haan kar do"'
            disabled={streaming}
            className="flex-1 rounded-xl border border-white/10 bg-black/30 px-4 py-2.5 text-sm outline-none focus:border-brand-500"
          />
          <button
            type="submit"
            disabled={streaming || !input.trim()}
            className="rounded-xl bg-brand-600 hover:bg-brand-500 disabled:opacity-50 px-4 py-2.5 text-white flex items-center gap-1.5 text-sm font-medium transition"
          >
            <Send className="h-4 w-4" /> Send
          </button>
        </form>
      </main>

      {/* Right panel: Live Cart */}
      <CartPanel
        cart={cart}
        preview={preview}
        busy={busyCart}
        onUpdateQty={handleUpdateQty}
        onClear={handleClearCart}
        onPreview={handlePreview}
        onPlace={handlePlace}
        highValueAcknowledged={highValueAck}
        onAckHighValue={() => setHighValueAck(true)}
      />
    </div>
  );
}

"use client";

import type { CartState, OrderPreview } from "@/lib/types";
import { AlertTriangle, Clock, Minus, Plus, ShoppingBag, Trash2 } from "lucide-react";

interface Props {
  cart: CartState | null;
  preview: OrderPreview | null;
  busy: boolean;
  onUpdateQty: (dishId: string, qty: number) => void;
  onClear: () => void;
  onPreview: () => void;
  onPlace: (confirmationId: string, confirmHighValue: boolean) => void;
  highValueAcknowledged: boolean;
  onAckHighValue: () => void;
}

export function CartPanel({
  cart,
  preview,
  busy,
  onUpdateQty,
  onClear,
  onPreview,
  onPlace,
  highValueAcknowledged,
  onAckHighValue,
}: Props) {
  const isEmpty = !cart || cart.items.length === 0;

  return (
    <aside className="w-80 shrink-0 border-l border-white/10 bg-[#10131b] flex flex-col">
      <div className="px-4 py-3.5 border-b border-white/10 flex items-center justify-between">
        <div className="flex items-center gap-2 font-semibold text-sm">
          <ShoppingBag className="h-4 w-4 text-brand-500" />
          <span>Live Cart</span>
          {!isEmpty && (
            <span className="rounded-full bg-brand-600/20 text-brand-400 px-2 py-0.5 text-xs">
              {cart.item_count}
            </span>
          )}
        </div>
        {!isEmpty && (
          <button
            type="button"
            disabled={busy}
            onClick={onClear}
            className="text-zinc-500 hover:text-red-400 transition"
            title="Clear cart"
          >
            <Trash2 className="h-4 w-4" />
          </button>
        )}
      </div>

      <div className="flex-1 overflow-y-auto p-4 space-y-3">
        {isEmpty ? (
          <div className="h-full flex flex-col items-center justify-center text-center text-zinc-500 px-4">
            <ShoppingBag className="h-10 w-10 mb-2 opacity-30" />
            <p className="text-sm font-medium text-zinc-400">Your cart is empty</p>
            <p className="text-xs mt-1">Ask Genie for something spicy, Jain, or under ₹300.</p>
          </div>
        ) : (
          <>
            {cart.restaurant && (
              <div className="rounded-xl border border-white/10 bg-white/5 p-3">
                <div className="flex items-center justify-between">
                  <span className="font-semibold text-sm">{cart.restaurant.name}</span>
                  <span className="text-[11px] text-amber-400">★ {cart.restaurant.rating.toFixed(1)}</span>
                </div>
                <div className="mt-1 flex items-center gap-3 text-[11px] text-zinc-400">
                  <span>{cart.restaurant.cuisine}</span>
                  {cart.eta_minutes && (
                    <span className="flex items-center gap-1 text-emerald-400">
                      <Clock className="h-3 w-3" /> {cart.eta_minutes} min
                    </span>
                  )}
                </div>
              </div>
            )}

            <div className="space-y-2">
              {cart.items.map((item) => (
                <div
                  key={item.id}
                  className="rounded-xl border border-white/10 bg-black/25 p-3 flex items-start justify-between gap-2"
                >
                  <div className="min-w-0">
                    <p className="text-sm font-medium truncate">{item.name}</p>
                    <p className="text-[11px] text-zinc-400 mt-0.5">
                      ₹{item.price} · {item.veg_type}
                      {item.jain_friendly ? " · Jain" : ""}
                    </p>
                  </div>
                  <div className="flex flex-col items-end gap-1.5 shrink-0">
                    <span className="text-sm font-semibold">₹{item.line_total}</span>
                    <div className="flex items-center gap-1 rounded-lg border border-white/10 bg-white/5 px-1 py-0.5">
                      <button
                        type="button"
                        disabled={busy}
                        onClick={() => onUpdateQty(item.id, item.quantity - 1)}
                        className="p-0.5 hover:text-brand-400"
                      >
                        <Minus className="h-3 w-3" />
                      </button>
                      <span className="w-5 text-center text-xs">{item.quantity}</span>
                      <button
                        type="button"
                        disabled={busy}
                        onClick={() => onUpdateQty(item.id, item.quantity + 1)}
                        className="p-0.5 hover:text-brand-400"
                      >
                        <Plus className="h-3 w-3" />
                      </button>
                    </div>
                  </div>
                </div>
              ))}
            </div>

            {cart.over_budget && (
              <div className="rounded-xl border border-amber-500/40 bg-amber-500/10 p-2.5 flex items-start gap-2 text-xs text-amber-200">
                <AlertTriangle className="h-4 w-4 shrink-0 mt-0.5" />
                <span>Total ₹{cart.total} is above your profile budget of ₹{cart.user_budget}.</span>
              </div>
            )}

            {cart.requires_high_value_confirm && (
              <div className="rounded-xl border border-red-500/40 bg-red-500/10 p-2.5 flex items-start gap-2 text-xs text-red-200">
                <AlertTriangle className="h-4 w-4 shrink-0 mt-0.5" />
                <span>High-value order (&gt; ₹2,000): requires a second explicit confirmation.</span>
              </div>
            )}
          </>
        )}
      </div>

      {!isEmpty && (
        <div className="p-4 border-t border-white/10 space-y-2.5 bg-[#0d1017]">
          <div className="space-y-1 text-xs">
            <div className="flex justify-between text-zinc-400">
              <span>Subtotal</span>
              <span>₹{cart.subtotal}</span>
            </div>
            <div className="flex justify-between text-zinc-400">
              <span>Delivery fee</span>
              <span>{cart.delivery_fee === 0 ? "FREE" : `₹${cart.delivery_fee}`}</span>
            </div>
            <div className="flex justify-between font-semibold text-sm pt-1 border-t border-white/10">
              <span>Total</span>
              <span>₹{cart.total}</span>
            </div>
            <p className="text-[11px] text-zinc-500 truncate pt-1" title={cart.delivery_address}>
              Deliver to: {cart.delivery_address}
            </p>
          </div>

          {!preview ? (
            <button
              type="button"
              disabled={busy}
              onClick={onPreview}
              className="w-full rounded-xl bg-brand-600 hover:bg-brand-500 disabled:opacity-50 py-2.5 text-sm font-semibold text-white transition"
            >
              Preview Order
            </button>
          ) : preview.requires_high_value_confirm && !highValueAcknowledged ? (
            <div className="space-y-2">
              <p className="text-[11px] text-red-300">
                Step 1/2: Confirm high-value order of ₹{preview.total}?
              </p>
              <button
                type="button"
                disabled={busy}
                onClick={onAckHighValue}
                className="w-full rounded-xl bg-amber-600 hover:bg-amber-500 py-2.5 text-sm font-semibold text-white transition"
              >
                Yes, ₹{preview.total} is right (Step 1/2)
              </button>
            </div>
          ) : (
            <button
              type="button"
              disabled={busy}
              onClick={() => onPlace(preview.confirmation_id, preview.requires_high_value_confirm)}
              className="w-full rounded-xl bg-emerald-600 hover:bg-emerald-500 disabled:opacity-50 py-2.5 text-sm font-semibold text-white transition"
            >
              {preview.requires_high_value_confirm
                ? `Confirm & Place Order (₹${preview.total}) — 2/2`
                : `Confirm & Place Order (₹${preview.total})`}
            </button>
          )}
        </div>
      )}
    </aside>
  );
}

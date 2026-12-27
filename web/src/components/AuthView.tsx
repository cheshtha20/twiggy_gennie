"use client";

import { useState } from "react";
import { login, signup } from "@/lib/api";
import { ALLERGENS, CITIES, type Diet, type UserProfile } from "@/lib/types";
import { Flame, ShieldCheck } from "lucide-react";

interface Props {
  onAuthenticated: (token: string, user: UserProfile) => void;
}

export function AuthView({ onAuthenticated }: Props) {
  const [mode, setMode] = useState<"login" | "signup">("signup");
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [fullName, setFullName] = useState("");
  const [city, setCity] = useState<string>("Bengaluru");
  const [address, setAddress] = useState("12 MG Road, Indiranagar, Bengaluru");
  const [diet, setDiet] = useState<Diet>("veg");
  const [allergens, setAllergens] = useState<string[]>([]);
  const [budget, setBudget] = useState<string>("500");
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  const toggleAllergen = (a: string) => {
    setAllergens((prev) => (prev.includes(a) ? prev.filter((x) => x !== a) : [...prev, a]));
  };

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    setError(null);
    setBusy(true);
    try {
      if (mode === "login") {
        const res = await login(email, password);
        onAuthenticated(res.token, res.user);
      } else {
        const res = await signup({
          email,
          password,
          full_name: fullName,
          city,
          delivery_address: address,
          diet,
          allergens,
          budget: budget ? Number(budget) : null,
        });
        onAuthenticated(res.token, res.user);
      }
    } catch (err) {
      setError(err instanceof Error ? err.message : "Authentication failed");
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="min-h-screen flex items-center justify-center p-6 bg-gradient-to-br from-[#0b0d12] via-[#131722] to-[#1c1310]">
      <div className="w-full max-w-md rounded-2xl border border-white/10 bg-[#12151e]/90 p-7 shadow-2xl backdrop-blur">
        <div className="flex items-center gap-3 mb-6">
          <div className="h-11 w-11 rounded-xl bg-brand-600/20 border border-brand-500/40 flex items-center justify-center text-brand-500">
            <Flame className="h-6 w-6" />
          </div>
          <div>
            <h1 className="text-xl font-bold tracking-tight">Twiggy Genie</h1>
            <p className="text-xs text-zinc-400">Safe MCP food ordering with deterministic guardrails</p>
          </div>
        </div>

        <div className="grid grid-cols-2 gap-1 rounded-xl bg-white/5 p-1 mb-5">
          {(["signup", "login"] as const).map((m) => (
            <button
              key={m}
              type="button"
              onClick={() => {
                setMode(m);
                setError(null);
              }}
              className={`rounded-lg py-2 text-sm font-medium transition ${
                mode === m ? "bg-brand-600 text-white shadow" : "text-zinc-400 hover:text-zinc-200"
              }`}
            >
              {m === "signup" ? "Create Account" : "Sign In"}
            </button>
          ))}
        </div>

        <form onSubmit={handleSubmit} className="space-y-3.5">
          {mode === "signup" && (
            <input
              type="text"
              placeholder="Full name"
              value={fullName}
              onChange={(e) => setFullName(e.target.value)}
              className="w-full rounded-xl border border-white/10 bg-black/30 px-3.5 py-2.5 text-sm outline-none focus:border-brand-500"
            />
          )}
          <input
            type="email"
            required
            placeholder="Email address"
            value={email}
            onChange={(e) => setEmail(e.target.value)}
            className="w-full rounded-xl border border-white/10 bg-black/30 px-3.5 py-2.5 text-sm outline-none focus:border-brand-500"
          />
          <input
            type="password"
            required
            minLength={6}
            placeholder="Password (min 6 chars)"
            value={password}
            onChange={(e) => setPassword(e.target.value)}
            className="w-full rounded-xl border border-white/10 bg-black/30 px-3.5 py-2.5 text-sm outline-none focus:border-brand-500"
          />

          {mode === "signup" && (
            <>
              <div className="grid grid-cols-2 gap-3">
                <div>
                  <label className="block text-[11px] uppercase tracking-wider text-zinc-400 mb-1">City</label>
                  <select
                    value={city}
                    onChange={(e) => setCity(e.target.value)}
                    className="w-full rounded-xl border border-white/10 bg-[#0d1017] px-3 py-2 text-sm outline-none focus:border-brand-500"
                  >
                    {CITIES.map((c) => (
                      <option key={c} value={c}>
                        {c}
                      </option>
                    ))}
                  </select>
                </div>
                <div>
                  <label className="block text-[11px] uppercase tracking-wider text-zinc-400 mb-1">Diet</label>
                  <select
                    value={diet}
                    onChange={(e) => setDiet(e.target.value as Diet)}
                    className="w-full rounded-xl border border-white/10 bg-[#0d1017] px-3 py-2 text-sm outline-none focus:border-brand-500"
                  >
                    <option value="veg">Veg</option>
                    <option value="jain">Jain</option>
                    <option value="eggetarian">Eggetarian</option>
                    <option value="nonveg">Non-Veg</option>
                  </select>
                </div>
              </div>

              <input
                type="text"
                required
                placeholder="Delivery address"
                value={address}
                onChange={(e) => setAddress(e.target.value)}
                className="w-full rounded-xl border border-white/10 bg-black/30 px-3.5 py-2.5 text-sm outline-none focus:border-brand-500"
              />

              <div>
                <label className="block text-[11px] uppercase tracking-wider text-zinc-400 mb-1.5">
                  Allergens (hard-blocked in code)
                </label>
                <div className="flex flex-wrap gap-1.5">
                  {ALLERGENS.map((a) => {
                    const active = allergens.includes(a);
                    return (
                      <button
                        key={a}
                        type="button"
                        onClick={() => toggleAllergen(a)}
                        className={`rounded-full px-2.5 py-1 text-xs border transition ${
                          active
                            ? "border-red-500/60 bg-red-500/20 text-red-200"
                            : "border-white/10 bg-white/5 text-zinc-400 hover:text-zinc-200"
                        }`}
                      >
                        {a.replace("_", " ")}
                      </button>
                    );
                  })}
                </div>
              </div>

              <div>
                <label className="block text-[11px] uppercase tracking-wider text-zinc-400 mb-1">
                  Default budget (₹)
                </label>
                <input
                  type="number"
                  min={50}
                  value={budget}
                  onChange={(e) => setBudget(e.target.value)}
                  className="w-full rounded-xl border border-white/10 bg-black/30 px-3.5 py-2 text-sm outline-none focus:border-brand-500"
                />
              </div>
            </>
          )}

          {error && (
            <div className="rounded-xl border border-red-500/40 bg-red-500/10 px-3 py-2 text-xs text-red-200">
              {error}
            </div>
          )}

          <button
            type="submit"
            disabled={busy}
            className="w-full rounded-xl bg-brand-600 hover:bg-brand-500 disabled:opacity-60 py-2.5 text-sm font-semibold text-white transition"
          >
            {busy ? "Please wait..." : mode === "signup" ? "Start Ordering with Genie" : "Sign In"}
          </button>
        </form>

        <div className="mt-5 flex items-center gap-2 text-[11px] text-zinc-500">
          <ShieldCheck className="h-4 w-4 text-emerald-500 shrink-0" />
          <span>Diet, allergen, closed-restaurant &amp; ₹2,000 re-confirmation rules are enforced server-side.</span>
        </div>
      </div>
    </div>
  );
}

"use client";

import { useState } from "react";
import type { ToolTraceEntry } from "@/lib/types";
import { AlertTriangle, CheckCircle2, ChevronDown, ChevronRight, Wrench } from "lucide-react";

export function ToolTrace({ trace }: { trace: ToolTraceEntry[] }) {
  const [open, setOpen] = useState(false);
  if (!trace || trace.length === 0) return null;

  return (
    <div className="mb-2 rounded-xl border border-white/10 bg-black/30 text-xs overflow-hidden">
      <button
        type="button"
        onClick={() => setOpen((v) => !v)}
        className="w-full flex items-center justify-between px-3 py-2 text-zinc-300 hover:bg-white/5 transition"
      >
        <span className="flex items-center gap-2">
          <Wrench className="h-3.5 w-3.5 text-brand-500" />
          <span>
            {trace.length} MCP tool call{trace.length > 1 ? "s" : ""}
          </span>
          <span className="text-zinc-500">
            ({Array.from(new Set(trace.map((t) => t.name))).join(", ")})
          </span>
        </span>
        {open ? <ChevronDown className="h-3.5 w-3.5" /> : <ChevronRight className="h-3.5 w-3.5" />}
      </button>

      {open && (
        <div className="border-t border-white/10 divide-y divide-white/5 max-h-64 overflow-y-auto">
          {trace.map((entry, idx) => (
            <div key={`${entry.name}-${idx}`} className="p-2.5 space-y-1">
              <div className="flex items-center justify-between">
                <span className="font-mono font-semibold text-brand-400">{entry.name}</span>
                {entry.is_error ? (
                  <span className="flex items-center gap-1 text-red-400">
                    <AlertTriangle className="h-3 w-3" /> blocked / error
                  </span>
                ) : (
                  <span className="flex items-center gap-1 text-emerald-400">
                    <CheckCircle2 className="h-3 w-3" /> ok
                  </span>
                )}
              </div>
              <pre className="text-[10px] text-zinc-400 bg-white/5 rounded p-1.5 overflow-x-auto">
                {JSON.stringify(entry.arguments, null, 2)}
              </pre>
              {entry.result !== undefined && (
                <pre className="text-[10px] text-zinc-300 bg-black/40 rounded p-1.5 overflow-x-auto max-h-28">
                  {typeof entry.result === "string"
                    ? entry.result
                    : JSON.stringify(entry.result, null, 2).slice(0, 600)}
                </pre>
              )}
            </div>
          ))}
        </div>
      )}
    </div>
  );
}

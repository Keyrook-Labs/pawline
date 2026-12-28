import { useState } from "react";
import type { ToolEntry } from "../lib/types";

export function summarizeTool(t: ToolEntry): string {
  const r = t.result as Record<string, unknown>;
  if (!t.ok) return String(r.error ?? (r.locked ? `locked · retry ${r.retryInSeconds}s` : `no match · ${r.attemptsRemaining} left`));
  switch (t.name) {
    case "lookup_pet_record": {
      const p = r.pet as Record<string, unknown> | undefined;
      return p ? `${p.name} · ${p.species} · ${p.weightKg} kg` : "no match";
    }
    case "calculate_toxin_risk":
      return r.anyExposure ? `ANY exposure → ${r.tier}` : `${r.doseMgKg} mg/kg → ${r.tier}`;
    case "find_nearest_er_clinics":
      return `3 ERs · rec ${String(r.recommendedId)}${r.needsDialysis ? " · dialysis" : ""}`;
    case "create_or_update_triage_case": {
      const c = r.case as Record<string, unknown> | undefined;
      return `${r.action} ${c?.caseId ?? ""} rev ${c?.revision ?? "?"} · ${c?.erBayCode ?? ""}`;
    }
    case "send_sms_care_card":
      return `${String(r.status)} · ${r.caseId} rev ${r.revision}`;
    case "escalate_er_vet_handoff":
      return `handoff → ${String(r.connectAction)}`;
    default:
      return "ok";
  }
}

export function ToolFeed({ tools }: { tools: ToolEntry[] }) {
  const [open, setOpen] = useState<number | null>(null);
  const items = [...tools].reverse();
  return (
    <section className="card feed" aria-label="Audited tool call feed">
      <header className="card-head">
        <h2>Audited Tool Calls</h2>
        <span className="card-sub mono">SQLite WAL · {tools.length} logged</span>
      </header>
      <ol className="feed-list">
        {items.length === 0 && <li className="empty">Every tool call is timed, persisted and shown here with its JSON arguments and result.</li>}
        {items.map((t) => (
          <li key={t.id} className={`feed-item${t.ok ? "" : " feed-err"}`}>
            <button className="feed-row" onClick={() => setOpen(open === t.id ? null : t.id)} aria-expanded={open === t.id}>
              <span className="feed-id mono">#{t.id}</span>
              <span className="feed-name mono">{t.name}</span>
              <span className="feed-ms mono">{t.latencyMs.toFixed(2)} ms</span>
              <span className="feed-sum">{summarizeTool(t)}</span>
            </button>
            {open === t.id && (
              <div className="feed-json mono">
                <div className="json-k">args</div>
                <pre>{JSON.stringify(t.args, null, 2)}</pre>
                <div className="json-k">result</div>
                <pre>{JSON.stringify(t.result, null, 2)}</pre>
              </div>
            )}
          </li>
        ))}
      </ol>
    </section>
  );
}

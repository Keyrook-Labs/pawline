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

function time(at: number): string {
  if (!at) return "";
  return new Date(at * 1000).toLocaleTimeString("en-US", { hour12: false });
}

export function AuditLog({ tools }: { tools: ToolEntry[] }) {
  const [open, setOpen] = useState<number | null>(null);
  const items = [...tools].reverse();
  return (
    <section className="audit" aria-label="Audited tool calls">
      <div className="section-head">
        <h2>Audited tool calls</h2>
        <span className="section-sub">Every call is timed and written to SQLite · {tools.length} logged</span>
      </div>
      <div className="audit-card">
        <table className="audit-table">
          <thead>
            <tr>
              <th scope="col">#</th>
              <th scope="col">Tool</th>
              <th scope="col">Result</th>
              <th scope="col" className="r">
                Latency
              </th>
              <th scope="col" className="r">
                Time
              </th>
            </tr>
          </thead>
          <tbody>
            {items.length === 0 && (
              <tr>
                <td colSpan={5} className="empty">
                  Tool calls appear here with their JSON arguments and results once the call starts.
                </td>
              </tr>
            )}
            {items.flatMap((t) => {
              const isOpen = open === t.id;
              const row = (
                <tr key={t.id} className={`audit-row${t.ok ? "" : " audit-err"}${isOpen ? " open" : ""}`} onClick={() => setOpen(isOpen ? null : t.id)}>
                  <td className="num muted">{t.id}</td>
                  <td>
                    <button className="tool-name" aria-expanded={isOpen}>
                      <span className="chev" aria-hidden>
                        ›
                      </span>
                      <code>{t.name}</code>
                    </button>
                  </td>
                  <td className="audit-sum">{summarizeTool(t)}</td>
                  <td className="r num">{t.latencyMs.toFixed(2)} ms</td>
                  <td className="r num muted">{time(t.at)}</td>
                </tr>
              );
              if (!isOpen) return [row];
              return [
                row,
                <tr key={`${t.id}-json`} className="audit-json">
                  <td />
                  <td colSpan={4}>
                    <div className="json-grid">
                      <div>
                        <div className="json-k">Arguments</div>
                        <pre>{JSON.stringify(t.args, null, 2)}</pre>
                      </div>
                      <div>
                        <div className="json-k">Result</div>
                        <pre>{JSON.stringify(t.result, null, 2)}</pre>
                      </div>
                    </div>
                  </td>
                </tr>,
              ];
            })}
          </tbody>
        </table>
      </div>
    </section>
  );
}

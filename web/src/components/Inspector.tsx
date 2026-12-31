import { useCallback, useEffect, useRef, useState, type ChangeEvent } from "react";
import { downloadAuditLog } from "../lib/auditExport";
import { formatSealCheckMessage, verifyAuditSeal } from "../lib/auditSeal";
import type { Frame } from "../lib/types";

export interface PreflightSnapshot {
  version: string;
  status: "ready" | "demo" | "degraded" | string;
  webhookSignature: string;
  conversationRelay: { path: string; status: string; simulator: string };
  voiceSdk: string;
  llm: { requested: string; active: string; status: string };
  sqlite: { write: string };
  sms: string;
  erTransfer: string;
}

interface Props {
  open: boolean;
  onClose: () => void;
  frames: Frame[];
  sessionId: string | null;
  consoleKey: string;
  onConsoleKey: (k: string) => void;
  onReset: () => void;
  health: Record<string, unknown> | null;
  tonesMuted?: boolean;
  onToggleTones?: () => void;
  /** Owner names on screen: the download is checked for them once more. */
  owners?: (string | null | undefined)[];
  canGlitch?: boolean;
  onSimulateGlitch?: () => void;
  canNudge?: boolean;
  onTestSilenceNudge?: () => void;
  canPartial?: boolean;
  onTestPartialCaption?: () => void;
  partialPrompt?: string | null;
  initialPreflight?: PreflightSnapshot | null;
}

export function frameSummary(f: Frame): string {
  const d = f.data;
  switch (d.type) {
    case "text":
      return `${d.last ? "last " : ""}"${String(d.token ?? "").slice(0, 60)}"`;
    case "prompt":
      return d.last === false ? "Interim speech" : `"${String(d.voicePrompt ?? "").slice(0, 60)}"`;
    case "dtmf":
      return `digit ${String(d.digit)}`;
    case "interrupt":
      return `@${d.durationUntilInterruptMs}ms "${String(d.utteranceUntilInterrupt ?? "").slice(-40)}"`;
    case "language":
      return `tts=${d.ttsLanguage} stt=${d.transcriptionLanguage}`;
    case "end":
      return d.handoffData ? "handoffData → /twiml/handoff" : "hangup";
    case "setup":
      return `callSid=${String(d.callSid ?? "").slice(0, 18)}`;
    case "error":
      return `${d.code ? `[${d.code}] ` : ""}${String(d.description ?? "line glitch").slice(0, 60)}`;
    case "info":
      return d.event === "silence_timeout" ? "Silence nudge drill" : "";
    default:
      return "";
  }
}

export function Inspector(p: Props & { initialHideTokens?: boolean }) {
  const [to, setTo] = useState("");
  const [dialMsg, setDialMsg] = useState<string | null>(null);
  const [exportMsg, setExportMsg] = useState<string | null>(null);
  const [preflight, setPreflight] = useState<PreflightSnapshot | null>(p.initialPreflight ?? null);
  const [preflightBusy, setPreflightBusy] = useState(false);
  const [hideTokens, setHideTokens] = useState(Boolean(p.initialHideTokens));
  const verifyRef = useRef<HTMLInputElement | null>(null);

  const onVerifyFile = async (e: ChangeEvent<HTMLInputElement>) => {
    const file = e.target.files?.[0];
    e.target.value = "";
    if (!file) return;
    setExportMsg("Verifying SHA-256 seal…");
    try {
      const seal = await verifyAuditSeal(await file.text());
      setExportMsg(formatSealCheckMessage(file.name, seal));
    } catch (err) {
      setExportMsg(`Verification failed: ${String(err)}`);
    }
  };

  const loadPreflight = useCallback(async () => {
    setPreflightBusy(true);
    try {
      const r = await fetch("/api/preflight", { cache: "no-store" });
      if (r.ok) setPreflight((await r.json()) as PreflightSnapshot);
    } catch {
      /* offline or test environment without server */
    } finally {
      setPreflightBusy(false);
    }
  }, []);

  useEffect(() => {
    if (p.open && !p.initialPreflight) void loadPreflight();
  }, [p.open, p.initialPreflight, loadPreflight]);
  const exportAudit = async () => {
    if (!p.sessionId) return;
    setExportMsg("Exporting…");
    try {
      const res = await downloadAuditLog(p.sessionId, p.consoleKey, fetch, p.owners ?? []);
      setExportMsg(
        res.ok
          ? `Saved ${res.filename} (PII redacted${res.sha256 ? ` · SHA-256 ${res.sha256.slice(0, 8)}… ${res.sealVerified === false ? "SEAL MISMATCH" : "✓"}` : ""})`
          : (res.error ?? "Export failed"),
      );
    } catch (e) {
      setExportMsg(String(e));
    }
  };
  const dial = async () => {
    setDialMsg("Dialing…");
    try {
      const r = await fetch("/api/call/outbound", {
        method: "POST",
        headers: { "Content-Type": "application/json", ...(p.consoleKey ? { "X-Console-Api-Key": p.consoleKey } : {}) },
        body: JSON.stringify({ to }),
      });
      const body = await r.json().catch(() => ({}));
      setDialMsg(r.ok ? `Queued ${body.callSid}` : `${r.status}: ${body.detail ?? "failed"}`);
    } catch (e) {
      setDialMsg(String(e));
    }
  };
  if (!p.open) return null;
  const tw = (p.health?.twilio ?? {}) as Record<string, boolean>;
  const llm = String(p.health?.llm ?? "Unknown");
  const checks = preflight ? [
    { label: "HMAC", value: preflight.webhookSignature, state: preflight.webhookSignature === "enforced" ? "ok" : "warn" },
    { label: "WSS", value: preflight.conversationRelay?.path, state: preflight.conversationRelay?.status === "registered" ? "ok" : "bad" },
    { label: "SQLite WAL", value: preflight.sqlite?.write, state: preflight.sqlite?.write === "ok" ? "ok" : "bad" },
    { label: "LLM", value: `${preflight.llm?.active} (${preflight.llm?.status})`, state: preflight.llm?.status === "configured" ? "ok" : "warn" },
    { label: "Voice SDK", value: preflight.voiceSdk, state: preflight.voiceSdk === "configured" ? "ok" : "warn" },
    { label: "SMS", value: preflight.sms, state: preflight.sms === "configured" ? "ok" : "warn" },
    { label: "ER transfer", value: preflight.erTransfer, state: preflight.erTransfer === "configured" ? "ok" : "warn" },
  ] : [
    { label: "LLM", value: llm, state: llm === "mock" || llm === "Unknown" ? "warn" : "ok" },
    { label: "HMAC", value: tw.signatureValidation ? "On" : "Off", state: tw.signatureValidation ? "ok" : "warn" },
    { label: "SMS", value: tw.sms ? "Configured" : "Preview only", state: tw.sms ? "ok" : "warn" },
    { label: "Voice SDK", value: tw.voiceSdk ? "Configured" : "Not configured", state: tw.voiceSdk ? "ok" : "warn" },
    { label: "ER transfer", value: tw.erVetLine ? "Configured" : "Not configured", state: tw.erVetLine ? "ok" : "warn" },
  ];
  return (
    <aside className="drawer" aria-label="Protocol inspector">
      <header className="drawer-head">
        <div>
          <h2>Protocol inspector</h2>
          <p className="section-sub mono">{p.sessionId ?? "No session yet"}</p>
        </div>
        <button className="btn btn-soft" onClick={p.onClose}>
          Close
        </button>
      </header>
      <div className="drawer-section" id="preflight-card" aria-label="Twilio live preflight readiness">
        <div className="drawer-section-head">
          <div className="k" title="/api/preflight">Twilio preflight</div>
          <div className="drawer-actions">
            {preflight && (
              <span className={`preflight-pill is-${preflight.status}`}>
                {preflight.status === "ready" ? "LIVE READY" : preflight.status === "degraded" ? "DEGRADED" : "DEMO MODE"}
              </span>
            )}
            <button className="btn btn-mini" id="preflight-refresh" onClick={() => void loadPreflight()} disabled={preflightBusy}>
              {preflightBusy ? "Checking…" : "Re-check"}
            </button>
          </div>
        </div>
        <ul className="preflight-grid">
          {checks.map(({ label, value, state }) => (
            <li key={label} className={`is-${state}`}>
              <span className="preflight-mark" aria-hidden>{state === "ok" ? "✓" : state === "bad" ? "×" : "–"}</span>
              <span className="sr-only">{state === "ok" ? "Ready: " : state === "bad" ? "Unavailable: " : "Check: "}</span>
              <span>{label} · {value}</span>
            </li>
          ))}
        </ul>
      </div>
      <div className="drawer-section">
        <div className="drawer-section-head">
          <div className="k">ConversationRelay frames</div>
          <div className="drawer-head-right">
            <label className="frame-filter-toggle" title="Hide outbound text token frames to inspect protocol events cleanly">
              <input type="checkbox" checked={hideTokens} onChange={(e) => setHideTokens(e.target.checked)} />
              <span>Hide tokens</span>
            </label>
            <span className="soft-pill tone-idle num">{p.frames.length} frames</span>
          </div>
        </div>
        <div className="drawer-drills">
          {p.onSimulateGlitch && (
            <button
              className="btn btn-mini"
              id="sim-line-glitch"
              onClick={p.onSimulateGlitch}
              disabled={!p.canGlitch}
              title="Send a ConversationRelay error frame to test graceful voice recovery"
            >
              Test Line Glitch
            </button>
          )}
          {p.onTestSilenceNudge && (
            <button
              className="btn btn-mini"
              id="sim-silence-nudge"
              onClick={p.onTestSilenceNudge}
              disabled={!p.canNudge}
              title="Trigger a caller silence check-in on the simulated line"
            >
              Test Silence Nudge
            </button>
          )}
          {p.onTestPartialCaption && (
            <button
              className="btn btn-mini"
              id="sim-partial-caption"
              onClick={p.onTestPartialCaption}
              disabled={!p.canPartial}
              title="Send a redacted ConversationRelay partial prompt (last: false) containing synthetic PIN & phone digits"
            >
              Test Live Caption
            </button>
          )}
        </div>
        <div className="drawer-audit-row">
          <button className="btn btn-mini" onClick={exportAudit} disabled={!p.sessionId} title="Export Audit Log (.json)">
            Export audit JSON
          </button>
          <button
            type="button"
            id="verify-audit-seal"
            className="btn btn-mini"
            onClick={() => verifyRef.current?.click()}
            title="Verify any exported Pawline audit JSON offline with WebCrypto SHA-256"
          >
            Verify seal (.json)
          </button>
          <input ref={verifyRef} type="file" accept=".json,application/json" style={{ display: "none" }} onChange={(e) => void onVerifyFile(e)} />
        </div>
        {p.partialPrompt && (
          <p className="inspector-partial" role="status" aria-label="Live redacted caption preview">
            <strong>Caller speaking…</strong> “{p.partialPrompt}”
          </p>
        )}
        {exportMsg && <p className="notice mono">{exportMsg}</p>}
        <ol className="frames mono">
          {(() => {
            const visible = hideTokens ? p.frames.filter((f) => f.data.type !== "text") : p.frames;
            const hiddenCount = p.frames.length - visible.length;
            if (visible.length === 0) {
              return <li className="muted">{hiddenCount > 0 ? `${hiddenCount} text token frames hidden.` : "No frames yet."}</li>;
            }
            return [...visible].reverse().map((f, i) => (
              <li key={`${f.at}-${i}`} className={`frame frame-${f.dir}`}>
                <span className="frame-dir">{f.dir === "in" ? "Twilio →" : "→ Twilio"}</span>
                <span className="frame-type">{String(f.data.type)}</span>
                <span className="frame-sum">{frameSummary(f)}</span>
              </li>
            ));
          })()}
        </ol>
      </div>
      {p.onToggleTones && (
        <div className="drawer-section drawer-section-head">
          <div className="k">Line tones</div>
          <button className={`toggle toggle-left${p.tonesMuted ? "" : " toggle-on"}`} onClick={p.onToggleTones} aria-pressed={!p.tonesMuted} aria-label="Ring, keypad and handoff chime" title="Ring, keypad and handoff chime">
            <span className="switch" aria-hidden>
              <i />
            </span>
            {p.tonesMuted ? "Off" : "On"}
          </button>
        </div>
      )}
      <div className="drawer-section">
        <label className="k" htmlFor="ckey">
          Operator console key
        </label>
        <input
          id="ckey"
          type="password"
          value={p.consoleKey}
          onChange={(e) => p.onConsoleKey(e.target.value)}
          placeholder="CONSOLE_API_KEY (live feed + outbound)"
          autoComplete="off"
        />
      </div>
      <div className="drawer-section">
        <label className="k" htmlFor="dial">
          Outbound PSTN call
        </label>
        <div className="row">
          <input id="dial" value={to} onChange={(e) => setTo(e.target.value)} placeholder="+12065550123" inputMode="tel" />
          <button className="btn btn-soft" onClick={dial} disabled={!/^\+[1-9]\d{7,14}$/.test(to)}>
            Call
          </button>
        </div>
        {dialMsg && <p className="notice mono">{dialMsg}</p>}
      </div>
      <div className="drawer-section">
        <button className="btn btn-soft" onClick={p.onReset} disabled={!p.sessionId}>
          Reset session
        </button>
      </div>
    </aside>
  );
}

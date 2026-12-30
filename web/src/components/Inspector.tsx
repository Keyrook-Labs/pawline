import { useState } from "react";
import { downloadAuditLog } from "../lib/auditExport";
import type { Frame } from "../lib/types";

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

export function Inspector(p: Props) {
  const [to, setTo] = useState("");
  const [dialMsg, setDialMsg] = useState<string | null>(null);
  const [exportMsg, setExportMsg] = useState<string | null>(null);
  const exportAudit = async () => {
    if (!p.sessionId) return;
    setExportMsg("Exporting…");
    try {
      const res = await downloadAuditLog(p.sessionId, p.consoleKey, fetch, p.owners ?? []);
      setExportMsg(res.ok ? `Saved ${res.filename} (PII redacted)` : (res.error ?? "Export failed"));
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
      <div className="drawer-section">
        <div className="row" style={{ justifyContent: "space-between", alignItems: "center", gap: "8px", flexWrap: "wrap" }}>
          <div className="k" style={{ margin: 0 }}>ConversationRelay frames</div>
          <div className="row" style={{ gap: "6px", flexWrap: "wrap" }}>
            {p.onSimulateGlitch && (
              <button
                className="btn btn-soft"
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
                className="btn btn-soft"
                id="sim-silence-nudge"
                onClick={p.onTestSilenceNudge}
                disabled={!p.canNudge}
                title="Trigger a caller silence check-in on the simulated line"
              >
                Test Silence Nudge
              </button>
            )}
            <button className="btn btn-soft" onClick={exportAudit} disabled={!p.sessionId}>
              Export Audit Log (.json)
            </button>
          </div>
        </div>
        {exportMsg && <p className="notice mono">{exportMsg}</p>}
        <ol className="frames mono">
          {p.frames.length === 0 && <li className="muted">No frames yet.</li>}
          {[...p.frames].reverse().map((f, i) => (
            <li key={`${f.at}-${i}`} className={`frame frame-${f.dir}`}>
              <span className="frame-dir">{f.dir === "in" ? "Twilio →" : "→ Twilio"}</span>
              <span className="frame-type">{String(f.data.type)}</span>
              <span className="frame-sum">{frameSummary(f)}</span>
            </li>
          ))}
        </ol>
      </div>
      {p.onToggleTones && (
        <div className="drawer-section">
          <div className="k">Line tones</div>
          <button className={`toggle toggle-left${p.tonesMuted ? "" : " toggle-on"}`} onClick={p.onToggleTones} aria-pressed={!p.tonesMuted}>
            <span className="switch" aria-hidden>
              <i />
            </span>
            Ring, keypad and handoff chime: {p.tonesMuted ? "Off" : "On"}
          </button>
          <p className="caps-note">Quiet WebAudio cues, armed by your first click. Never speech.</p>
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
        <div className="k">Deployment</div>
        <ul className="caps">
          <li>LLM · {String(p.health?.llm ?? "?")}</li>
          <li>Signature validation · {tw.signatureValidation ? "on" : "off"}</li>
          <li>Twilio SMS · {tw.sms ? "configured" : "preview only"}</li>
          <li>Voice SDK · {tw.voiceSdk ? "configured" : "not configured"}</li>
          <li>ER DVM line · {tw.erVetLine ? "configured" : "not configured"}</li>
        </ul>
        <button className="btn btn-soft" onClick={p.onReset} disabled={!p.sessionId}>
          Reset session
        </button>
      </div>
    </aside>
  );
}

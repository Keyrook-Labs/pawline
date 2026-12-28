import { KEYPAD_LAYOUT, KEYPAD_LETTERS } from "../lib/dtmf";
import { CUES } from "../lib/demo";
import { callTimer } from "../lib/format";
import type { SpeakerProgress } from "../lib/speech";
import type { Pet, PinState } from "../lib/types";

export type LineState = "idle" | "connecting" | "live" | "handoff" | "ended";

export const LED_SEGMENTS = 20;

/** Deterministic level meter: lit segment count for a given activity and clock tick. */
export function ledLevel(active: boolean, tick: number, seed = 0): number {
  if (!active) return 0;
  const wave = Math.abs(Math.sin(tick / 2.3 + seed)) * 0.55 + Math.abs(Math.sin(tick / 5.1 + seed * 0.7)) * 0.35;
  return Math.max(3, Math.min(LED_SEGMENTS, Math.round(wave * LED_SEGMENTS)));
}

interface Props {
  line: LineState;
  via: "sim" | "twilio" | null;
  elapsed: number;
  progress: SpeakerProgress;
  micActive: boolean;
  tick: number;
  pin: PinState;
  pinEcho: string;
  pet: Pet | null;
  notice: string | null;
  cueStep: number;
  onAnswer: () => void;
  onHangup: () => void;
  onTwilio: () => void;
  onTalkStart: () => void;
  onTalkEnd: () => void;
  onBargeIn: () => void;
  onKey: (d: string) => void;
  onCue: (step: number) => void;
}

const LINE_TEXT: Record<LineState, string> = {
  idle: "LINE IDLE",
  connecting: "CONNECTING",
  live: "LIVE",
  handoff: "HANDOFF → ER DVM",
  ended: "CALL ENDED",
};

export function VoiceLine(p: Props) {
  const live = p.line === "live";
  const lit = ledLevel(p.progress.speaking || p.micActive, p.tick, p.progress.text.length % 7);
  const ledTone = p.micActive ? "led-mic" : "led-agent";
  const slots = Array.from({ length: 4 }, (_, i) => p.pinEcho[i] ?? "");
  const locked = p.pin.lockedFor > 0;
  return (
    <section className="card voice" aria-label="Voice line">
      <header className="card-head">
        <h2>Voice Line</h2>
        <span className={`line-state mono line-${p.line}`}>
          <i className="dot" aria-hidden />
          {LINE_TEXT[p.line]}
          {p.via && p.line !== "idle" ? ` · ${p.via === "sim" ? "SIM" : "TWILIO"}` : ""} · {callTimer(p.elapsed)}
        </span>
      </header>

      <div className="voice-buttons">
        {live || p.line === "connecting" ? (
          <button className="btn btn-ink" onClick={p.onHangup}>
            Hang Up
          </button>
        ) : (
          <button className="btn btn-primary" onClick={p.onAnswer}>
            Answer Line
          </button>
        )}
        <button className="btn" onClick={p.onTwilio} disabled={live}>
          Via Twilio
        </button>
        <button
          className={`btn${p.micActive ? " btn-held" : ""}`}
          disabled={!live}
          onPointerDown={p.onTalkStart}
          onPointerUp={p.onTalkEnd}
          onPointerLeave={() => p.micActive && p.onTalkEnd()}
        >
          Hold to Talk
        </button>
        <button className="btn btn-crit" disabled={!live} onClick={p.onBargeIn} title="Cut in while the agent is speaking">
          Barge-In
        </button>
      </div>

      <div className="led-row">
        <div className="led" role="meter" aria-valuemin={0} aria-valuemax={LED_SEGMENTS} aria-valuenow={lit} aria-label="Audio level">
          {Array.from({ length: LED_SEGMENTS }, (_, i) => (
            <span key={i} className={i < lit ? `seg ${ledTone}` : "seg"} />
          ))}
        </div>
        <span className="led-label mono">
          {p.micActive ? "CALLER MIC" : p.progress.speaking ? `AGENT TTS ${Math.round(p.progress.ratio * 100)}%` : "QUIET"}
        </span>
      </div>
      {p.notice && <p className="notice">{p.notice}</p>}

      <div className="pin-zone">
        <div className="keypad" role="group" aria-label="DTMF keypad">
          {KEYPAD_LAYOUT.map((d) => (
            <button key={d} className="key" disabled={!live} onClick={() => p.onKey(d)} aria-label={`DTMF ${d}`}>
              <span className="key-d mono">{d}</span>
              <span className="key-l">{KEYPAD_LETTERS[d] ?? ""}</span>
            </button>
          ))}
        </div>
        <div className="pin-side">
          <div className="k">Clinic PIN</div>
          <div className="pin-slots" aria-label="PIN entry">
            {slots.map((d, i) => (
              <span key={i} className={`pin-slot mono${d ? " filled" : ""}`}>
                {d ? "•" : ""}
              </span>
            ))}
          </div>
          <div className="pin-status mono">
            {locked ? (
              <span className="v-crit">LOCKED · {p.pin.lockedFor}s</span>
            ) : p.pin.verified ? (
              <span className="v-ok">VERIFIED</span>
            ) : (
              <span>{p.pin.remaining}/5 tries left</span>
            )}
          </div>
          <div className="pet-chip">
            {p.pet ? (
              <>
                <strong>
                  {p.pet.name} · {p.pet.species}
                </strong>
                <span className="mono">
                  {p.pet.weightLb} lb · {p.pet.weightKg} kg
                </span>
              </>
            ) : (
              <span className="muted">Demo PINs 3104 Biscuit · 6280 Mochi</span>
            )}
          </div>
        </div>
      </div>

      <div className="cues" aria-label="Live triage cue">
        <span className="k">Triage cue</span>
        {CUES.map((c) => (
          <button
            key={c.step}
            className={`cue${p.cueStep >= c.step ? " cue-done" : ""}`}
            disabled={!live}
            onClick={() => p.onCue(c.step)}
            title={c.detail}
          >
            <span className="mono">{c.step}</span> {c.label}
          </button>
        ))}
      </div>
    </section>
  );
}

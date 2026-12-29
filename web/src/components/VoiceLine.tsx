import { useState } from "react";
import { KEYPAD_LAYOUT, KEYPAD_LETTERS } from "../lib/dtmf";
import { callTimer } from "../lib/format";
import type { SpeakerProgress } from "../lib/speech";
import type { PinState } from "../lib/types";

export type LineState = "idle" | "connecting" | "live" | "handoff" | "ended" | "watching";

export const WATCH_LABEL = "Watch Live Calls";
export const LISTENING_NOTE = "Listening for live Twilio PSTN calls...";

export const LED_SEGMENTS = 20;

/** Deterministic level meter: lit segment count for a given activity and clock tick. */
export function ledLevel(active: boolean, tick: number, seed = 0): number {
  if (!active) return 0;
  const wave = Math.abs(Math.sin(tick / 2.3 + seed)) * 0.55 + Math.abs(Math.sin(tick / 5.1 + seed * 0.7)) * 0.35;
  return Math.max(3, Math.min(LED_SEGMENTS, Math.round(wave * LED_SEGMENTS)));
}

/** Bar heights (0..1) for the voice capsule: a resting hairline when quiet, a moving waveform when active. */
export function capsuleBars(active: boolean, tick: number, count = 14): number[] {
  return Array.from({ length: count }, (_, i) => {
    if (!active) return 0.12;
    const env = Math.sin((Math.PI * (i + 0.5)) / count) * 0.65 + 0.35;
    return Math.round(Math.min(1, (ledLevel(true, tick, i * 0.55) / LED_SEGMENTS) * env + 0.08) * 100) / 100;
  });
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
  language: string;
  notice: string | null;
  onAnswer: () => void;
  onHangup: () => void;
  onTwilio: () => void;
  onTalkStart: () => void;
  onTalkEnd: () => void;
  onBargeIn: () => void;
  onKey: (d: string) => void;
  /** Watch Live Calls: follow incoming phone calls without placing one from the browser. */
  watching?: boolean;
  /** Watching, with no phone call on screen yet. */
  listening?: boolean;
  onWatch?: () => void;
  /** Overrides the status line, e.g. with where the vet transfer stands. */
  statusText?: string;
  statusDot?: LineState;
}

const LINE_TEXT: Record<LineState, string> = {
  idle: "Line idle",
  connecting: "Connecting",
  live: "On call",
  handoff: "Bridging to ER vet",
  ended: "Call ended",
  watching: "Watching live calls",
};

export function VoiceLine(p: Props) {
  const live = p.line === "live";
  const busy = live || p.line === "connecting";
  const [keypadOpen, setKeypadOpen] = useState(false);
  const verified = p.pin.verified;
  // A watched phone caller has their own keypad and voice: the console only shows the call.
  const showKeypad = !p.watching && (!verified || keypadOpen);
  const active = p.progress.speaking || p.micActive;
  const bars = capsuleBars(active, p.tick);
  const slots = Array.from({ length: 4 }, (_, i) => p.pinEcho[i] ?? "");
  const locked = p.pin.lockedFor > 0;
  const es = p.language.toLowerCase().startsWith("es");
  const levelText = p.micActive ? "Caller mic" : p.progress.speaking ? `Pawline ${Math.round(p.progress.ratio * 100)}%` : busy ? "Listening" : "Quiet";
  const status = p.statusText ?? LINE_TEXT[p.line];

  return (
    <section className="voice" aria-label="Voice line">
      <div className="voice-status">
        <span className={`line-dot line-${p.statusDot ?? p.line}`} aria-hidden />
        <span className="line-text">
          {status}
          {p.via && p.line !== "idle" && p.line !== "watching" ? ` · ${p.via === "sim" ? "browser line" : "Twilio WebRTC"}` : ""}
        </span>
        <span className="line-timer num">{callTimer(p.elapsed)}</span>
      </div>

      <div className="call-row">
        {busy ? (
          <>
            <button className="btn btn-call btn-hang" onClick={p.onHangup}>
              <PhoneIcon down /> Hang Up
            </button>
            <button className="btn btn-call btn-barge" disabled={!live} onClick={p.onBargeIn} title="Cut in while Pawline is speaking">
              Barge-In
            </button>
          </>
        ) : (
          <>
            <button className="btn btn-call btn-answer" onClick={p.onAnswer}>
              <PhoneIcon /> Answer Line (Demo)
            </button>
            <button className="btn btn-soft" onClick={p.onTwilio}>
              Via Twilio
            </button>
          </>
        )}
      </div>
      {!busy && p.onWatch && (
        <button type="button" className={`btn btn-watch${p.watching ? " btn-watch-on" : ""}`} aria-pressed={!!p.watching} onClick={p.onWatch}>
          <span className="watch-dot" aria-hidden />
          {p.watching ? "Stop Watching" : WATCH_LABEL}
        </button>
      )}

      {!p.watching && (
        <>
          <div className="level-row">
        <div
          className={`capsule${p.micActive ? " capsule-mic" : active ? " capsule-agent" : ""}`}
          role="meter"
          aria-valuemin={0}
          aria-valuemax={LED_SEGMENTS}
          aria-valuenow={ledLevel(active, p.tick)}
          aria-label="Audio level"
        >
          <span className="capsule-bars" aria-hidden>
            {bars.map((h, i) => (
              <i key={i} style={{ transform: `scaleY(${h})` }} />
            ))}
          </span>
          <span className="capsule-text">{levelText}</span>
        </div>
            <span className="lang-pill" aria-label={`Language ${es ? "Spanish" : "English"}`}>
              <span className={es ? "" : "on"}>EN</span>
              <span className={es ? "on" : ""}>ES</span>
            </span>
          </div>
          <button
            className={`btn btn-talk${p.micActive ? " btn-held" : ""}`}
            disabled={!live}
            onPointerDown={p.onTalkStart}
            onPointerUp={p.onTalkEnd}
            onPointerLeave={() => p.micActive && p.onTalkEnd()}
          >
            <MicIcon /> {p.micActive ? "Listening…" : "Hold to Talk"}
          </button>
        </>
      )}
      {p.watching && (
        <p className="watch-note" role="status">
          {p.listening ? LISTENING_NOTE : "Following phone calls · simulator calls are hidden"}
        </p>
      )}
      {p.notice && <p className="notice">{p.notice}</p>}

      <div className="pin">
        <div className="pin-head">
          <span className="pin-label">Clinic PIN</span>
          <span className="pin-slots" aria-label="PIN entry">
            {slots.map((d, i) => (
              <i key={i} className={d ? "filled" : ""} />
            ))}
          </span>
          <span className="pin-status">
            {locked ? (
              <span className="t-crit">Locked · {p.pin.lockedFor}s</span>
            ) : verified ? (
              <span className="t-ok">
                <CheckIcon /> Verified
              </span>
            ) : (
              <span>{p.pin.remaining} of 5 tries</span>
            )}
          </span>
          {verified && !p.watching && (
            <button className="link-btn" onClick={() => setKeypadOpen((o) => !o)} aria-expanded={showKeypad}>
              {showKeypad ? "Hide keypad" : "Keypad"}
            </button>
          )}
        </div>
        {showKeypad && (
          <div className="keypad" role="group" aria-label="DTMF keypad">
            {KEYPAD_LAYOUT.map((d) => (
              <button key={d} className="key" disabled={!live} onClick={() => p.onKey(d)} aria-label={`DTMF ${d}`}>
                <span className="key-d">{d}</span>
                <span className="key-l">{KEYPAD_LETTERS[d] ?? ""}</span>
              </button>
            ))}
          </div>
        )}
      </div>
    </section>
  );
}

function PhoneIcon({ down = false }: { down?: boolean }) {
  return (
    <svg viewBox="0 0 24 24" width="16" height="16" aria-hidden style={down ? { transform: "rotate(135deg)" } : undefined}>
      <path
        d="M6.6 10.8a15.1 15.1 0 0 0 6.6 6.6l2.2-2.2a1 1 0 0 1 1-.25 11.4 11.4 0 0 0 3.6.57 1 1 0 0 1 1 1V20a1 1 0 0 1-1 1A17 17 0 0 1 3 4a1 1 0 0 1 1-1h3.5a1 1 0 0 1 1 1c0 1.25.2 2.45.57 3.57a1 1 0 0 1-.25 1z"
        fill="currentColor"
      />
    </svg>
  );
}

function MicIcon() {
  return (
    <svg viewBox="0 0 24 24" width="15" height="15" aria-hidden>
      <rect x="9" y="3" width="6" height="11" rx="3" fill="currentColor" />
      <path d="M6 11a6 6 0 0 0 12 0M12 17v4" stroke="currentColor" strokeWidth="1.8" fill="none" strokeLinecap="round" />
    </svg>
  );
}

export function CheckIcon() {
  return (
    <svg viewBox="0 0 16 16" width="12" height="12" aria-hidden>
      <path d="M3.5 8.5l3 3 6-7" stroke="currentColor" strokeWidth="2" fill="none" strokeLinecap="round" strokeLinejoin="round" />
    </svg>
  );
}

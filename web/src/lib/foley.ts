/**
 * Clinical telephony foley: short, quiet WebAudio cues for the browser line.
 *
 * Pure oscillators only. This module never touches `speechSynthesis`. Browsers only allow audio
 * after a user gesture, and Pawline goes further: no AudioContext is even created until `arm()` is
 * called from a trusted click or key press, so `?demo=1` autoplay and headless captures stay silent.
 */
import { DTMF_FREQUENCIES } from "./dtmf";

/** North American ring tone pair (ITU-T E.180 / ANSI T1.401): 440 Hz + 480 Hz. */
export const RING_HZ: readonly [number, number] = [440, 480];
/** Gentle double ring, seconds from start: [on, off] bursts (shorter than the 2 s on / 4 s off line cadence). */
export const RING_BURSTS: readonly (readonly [number, number])[] = [
  [0, 0.42],
  [0.62, 1.04],
];
/** ITU-T Q.24 asks for at least 40 ms of tone; 110 ms reads clearly as a key press. */
export const DTMF_TONE_MS = 110;
/** Soft two-note chime (A5 then E6, a perfect fifth) for ER handoff / Rev 2 escalation. */
export const CHIME_HZ: readonly [number, number] = [880, 1318.51];
export const CHIME_GAP_S = 0.16;
export const CHIME_DECAY_S = 1.1;
/** Peak gains. Deliberately low: these sit under a conversation, they don't announce themselves. */
export const FOLEY_GAIN = { ring: 0.035, dtmf: 0.05, chime: 0.045 } as const;
export const DEFAULT_TONES_MUTED = false;

interface ParamLike {
  value: number;
  setValueAtTime(v: number, t: number): unknown;
  linearRampToValueAtTime(v: number, t: number): unknown;
  exponentialRampToValueAtTime(v: number, t: number): unknown;
}

interface NodeLike {
  connect(dest: unknown): unknown;
}

export interface OscLike extends NodeLike {
  type: string;
  frequency: ParamLike;
  start(t?: number): void;
  stop(t?: number): void;
}

export interface GainLike extends NodeLike {
  gain: ParamLike;
}

export interface AudioCtxLike {
  currentTime: number;
  destination: unknown;
  state?: string;
  resume?: () => Promise<void> | void;
  createOscillator(): OscLike;
  createGain(): GainLike;
}

function browserContext(): AudioCtxLike | null {
  if (typeof window === "undefined") return null;
  const W = window as unknown as { AudioContext?: new () => AudioCtxLike; webkitAudioContext?: new () => AudioCtxLike };
  const Ctor = W.AudioContext ?? W.webkitAudioContext;
  if (!Ctor) return null;
  try {
    return new Ctor();
  } catch {
    return null;
  }
}

export type FoleyCue = "ring" | "dtmf" | "chime";

/** Events that carry user activation: mouse arrives on pointerdown, touch on pointerup. */
export const GESTURE_EVENTS = ["pointerdown", "pointerup", "keydown"] as const;

/** Arm `foley` from trusted gestures on `target` (script-dispatched events don't count). Returns a cleanup. */
export function armOnGesture(target: Pick<EventTarget, "addEventListener" | "removeEventListener">, foley: Pick<Foley, "arm">): () => void {
  const arm = (e: Event) => {
    // Escape is not a user activation (HTML spec): arming on it only draws a browser autoplay warning.
    if (e.isTrusted && (e as KeyboardEvent).key !== "Escape") foley.arm();
  };
  for (const type of GESTURE_EVENTS) target.addEventListener(type, arm, true);
  return () => {
    for (const type of GESTURE_EVENTS) target.removeEventListener(type, arm, true);
  };
}

export class Foley {
  muted: boolean;
  private ctx: AudioCtxLike | null = null;
  private armedFlag = false;
  private readonly create: () => AudioCtxLike | null;

  constructor(opts: { muted?: boolean; createContext?: () => AudioCtxLike | null } = {}) {
    this.muted = opts.muted ?? DEFAULT_TONES_MUTED;
    this.create = opts.createContext ?? browserContext;
  }

  get armed(): boolean {
    return this.armedFlag;
  }

  /** Call only from a trusted user gesture (click / key press). Creates or resumes the AudioContext. */
  arm(): boolean {
    if (!this.ctx) this.ctx = this.create();
    if (!this.ctx) return false;
    this.armedFlag = true;
    if (this.ctx.state === "suspended") void this.ctx.resume?.();
    return true;
  }

  setMuted(muted: boolean): void {
    this.muted = muted;
  }

  /** Gentle incoming ER line ring. */
  ring(): boolean {
    const ctx = this.ready();
    if (!ctx) return false;
    for (const [on, off] of RING_BURSTS) this.tone(ctx, RING_HZ, ctx.currentTime + on, off - on, FOLEY_GAIN.ring, 0.03, 0.08);
    return true;
  }

  /** ITU-T Q.23 dual tone for one keypad digit. */
  dtmf(digit: string): boolean {
    const pair = DTMF_FREQUENCIES[digit];
    const ctx = pair ? this.ready() : null;
    if (!ctx || !pair) return false;
    this.tone(ctx, pair, ctx.currentTime, DTMF_TONE_MS / 1000, FOLEY_GAIN.dtmf, 0.005, 0.015);
    return true;
  }

  /** Soft clinical chime when the ER handoff or a Rev 2 escalation commits. */
  chime(): boolean {
    const ctx = this.ready();
    if (!ctx) return false;
    CHIME_HZ.forEach((f, i) => this.bell(ctx, f, ctx.currentTime + i * CHIME_GAP_S, FOLEY_GAIN.chime * (i ? 0.8 : 1)));
    return true;
  }

  play(cue: FoleyCue, digit = ""): boolean {
    return cue === "ring" ? this.ring() : cue === "chime" ? this.chime() : this.dtmf(digit);
  }

  private ready(): AudioCtxLike | null {
    return this.armedFlag && !this.muted ? this.ctx : null;
  }

  /** Summed sine tones with a short linear attack/release so there are no clicks. */
  private tone(ctx: AudioCtxLike, freqs: readonly number[], start: number, dur: number, peak: number, attack: number, release: number): void {
    try {
      const g = ctx.createGain();
      g.gain.setValueAtTime(0, start);
      g.gain.linearRampToValueAtTime(peak, start + attack);
      g.gain.setValueAtTime(peak, start + Math.max(attack, dur - release));
      g.gain.linearRampToValueAtTime(0, start + dur);
      g.connect(ctx.destination);
      for (const f of freqs) {
        const o = ctx.createOscillator();
        o.type = "sine";
        o.frequency.value = f;
        o.connect(g);
        o.start(start);
        o.stop(start + dur + 0.02);
      }
    } catch {
      /* audio unavailable: the line still works */
    }
  }

  /** Single struck note with an exponential decay. */
  private bell(ctx: AudioCtxLike, freq: number, start: number, peak: number): void {
    try {
      const g = ctx.createGain();
      g.gain.setValueAtTime(0.0001, start);
      g.gain.exponentialRampToValueAtTime(peak, start + 0.012);
      g.gain.exponentialRampToValueAtTime(0.0001, start + CHIME_DECAY_S);
      g.connect(ctx.destination);
      const o = ctx.createOscillator();
      o.type = "sine";
      o.frequency.value = freq;
      o.connect(g);
      o.start(start);
      o.stop(start + CHIME_DECAY_S + 0.05);
    } catch {
      /* audio unavailable */
    }
  }
}

/**
 * Simulated agent speech for the browser line.
 *
 * Real calls are voiced by Twilio with Google Neural2 voices. In the browser we only
 * keep TTS *timing* (so barge-in can compute `utteranceUntilInterrupt`); the robotic
 * OS voice stays muted unless the operator explicitly turns it on.
 */

export const DEFAULT_OS_VOICE_MUTED = true;
export const SIM_CHARS_PER_SECOND = 15; // ~160 wpm, close to Neural2 telephony pacing

/** Text the caller has heard after `elapsedMs`, cut back to a whole word. */
export function spokenPrefix(text: string, elapsedMs: number, cps = SIM_CHARS_PER_SECOND): string {
  if (elapsedMs <= 0 || !text) return "";
  const chars = Math.floor((elapsedMs / 1000) * cps);
  if (chars >= text.length) return text;
  const cut = text.lastIndexOf(" ", chars);
  if (cut <= 0) return "";
  return text.slice(0, cut).trimEnd();
}

export function spokenRatio(text: string, elapsedMs: number, cps = SIM_CHARS_PER_SECOND): number {
  if (!text) return 0;
  return Math.min(1, Math.max(0, ((elapsedMs / 1000) * cps) / text.length));
}

export interface SpeakerProgress {
  text: string;
  spokenChars: number;
  ratio: number;
  speaking: boolean;
}

interface SynthLike {
  speak(u: SpeechSynthesisUtterance): void;
  cancel(): void;
}

export class SimSpeaker {
  muted: boolean;
  text = "";
  private startedAt: number | null = null;
  private complete = false;
  private interrupted = false;
  private readonly now: () => number;
  private readonly synth: SynthLike | null;

  constructor(opts: { muted?: boolean; now?: () => number; synth?: SynthLike | null } = {}) {
    this.muted = opts.muted ?? DEFAULT_OS_VOICE_MUTED;
    this.now = opts.now ?? (() => performance.now());
    this.synth =
      opts.synth !== undefined ? opts.synth : typeof window !== "undefined" && "speechSynthesis" in window ? window.speechSynthesis : null;
  }

  push(token: string, last: boolean, lang = "en-US"): void {
    if (this.startedAt === null || this.complete || this.interrupted) {
      if (this.complete || this.interrupted) this.text = "";
      this.startedAt = this.now();
      this.complete = false;
      this.interrupted = false;
    }
    this.text += token;
    if (last) this.complete = true;
    if (!this.muted && this.synth && typeof SpeechSynthesisUtterance !== "undefined") {
      const u = new SpeechSynthesisUtterance(token);
      u.lang = lang;
      this.synth.speak(u);
    }
  }

  elapsed(): number {
    return this.startedAt === null ? 0 : this.now() - this.startedAt;
  }

  progress(): SpeakerProgress {
    if (this.startedAt === null || this.interrupted) {
      return { text: this.text, spokenChars: this.interrupted ? this.text.length : 0, ratio: 0, speaking: false };
    }
    const heard = spokenPrefix(this.text, this.elapsed());
    const raw = Math.floor((this.elapsed() / 1000) * SIM_CHARS_PER_SECOND);
    const spokenChars = Math.min(this.text.length, raw);
    const speaking = !(this.complete && spokenChars >= this.text.length);
    return { text: this.text, spokenChars: Math.max(heard.length, spokenChars), ratio: spokenRatio(this.text, this.elapsed()), speaking };
  }

  get speaking(): boolean {
    return this.progress().speaking;
  }

  /** Stop speaking and report what the caller actually heard (ConversationRelay `interrupt`). */
  interrupt(): { utteranceUntilInterrupt: string; durationUntilInterruptMs: number } | null {
    if (!this.speaking) return null;
    const duration = Math.round(this.elapsed());
    const heard = spokenPrefix(this.text, duration);
    this.interrupted = true;
    this.synth?.cancel();
    return { utteranceUntilInterrupt: heard, durationUntilInterruptMs: duration };
  }

  setMuted(muted: boolean): void {
    this.muted = muted;
    if (muted) this.synth?.cancel();
  }

  reset(): void {
    this.text = "";
    this.startedAt = null;
    this.complete = false;
    this.interrupted = false;
    this.synth?.cancel();
  }
}

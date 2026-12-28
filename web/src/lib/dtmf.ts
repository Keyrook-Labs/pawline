/** ITU-T Q.23 dual-tone multi-frequency pairs: [row Hz, column Hz]. */
export const DTMF_FREQUENCIES: Record<string, [number, number]> = {
  "1": [697, 1209], "2": [697, 1336], "3": [697, 1477],
  "4": [770, 1209], "5": [770, 1336], "6": [770, 1477],
  "7": [852, 1209], "8": [852, 1336], "9": [852, 1477],
  "*": [941, 1209], "0": [941, 1336], "#": [941, 1477],
};

export const KEYPAD_LAYOUT = ["1", "2", "3", "4", "5", "6", "7", "8", "9", "*", "0", "#"];

export const KEYPAD_LETTERS: Record<string, string> = {
  "2": "ABC", "3": "DEF", "4": "GHI", "5": "JKL", "6": "MNO", "7": "PQRS", "8": "TUV", "9": "WXYZ", "0": "+",
};

export function dtmfPair(digit: string): [number, number] | null {
  return DTMF_FREQUENCIES[digit] ?? null;
}

let ctx: AudioContext | null = null;

/** Play a short, quiet DTMF tone (keypad feedback only; never speech). */
export function playDtmf(digit: string, durationMs = 120): void {
  const pair = dtmfPair(digit);
  if (!pair || typeof window === "undefined") return;
  const Ctor = window.AudioContext ?? (window as unknown as { webkitAudioContext?: typeof AudioContext }).webkitAudioContext;
  if (!Ctor) return;
  try {
    ctx = ctx ?? new Ctor();
    const gain = ctx.createGain();
    gain.gain.value = 0.06;
    gain.connect(ctx.destination);
    const stopAt = ctx.currentTime + durationMs / 1000;
    for (const f of pair) {
      const osc = ctx.createOscillator();
      osc.frequency.value = f;
      osc.connect(gain);
      osc.start();
      osc.stop(stopAt);
    }
  } catch {
    /* audio unavailable: keypad still works */
  }
}

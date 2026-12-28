import { readFileSync } from "node:fs";
import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { afterEach, describe, expect, it, vi } from "vitest";
import App from "../App";
import { DTMF_FREQUENCIES } from "./dtmf";
import {
  CHIME_GAP_S, CHIME_HZ, DEFAULT_TONES_MUTED, DTMF_TONE_MS, FOLEY_GAIN, Foley, GESTURE_EVENTS, RING_BURSTS, RING_HZ, armOnGesture,
  type AudioCtxLike,
} from "./foley";

/** Records what would have been played: every oscillator and the peak of every gain envelope. */
function fakeContext(state = "running") {
  const tones: { hz: number; type: string; at: number; until: number }[] = [];
  const peaks: number[] = [];
  const resume = vi.fn();
  const param = (seen: (v: number) => void) => ({ value: 0, setValueAtTime: seen, linearRampToValueAtTime: seen, exponentialRampToValueAtTime: seen });
  const ctx: AudioCtxLike = {
    currentTime: 10,
    destination: {},
    state,
    resume,
    createOscillator: () => {
      const tone = { hz: 0, type: "", at: 0, until: 0 };
      tones.push(tone);
      return {
        set type(v: string) {
          tone.type = v;
        },
        frequency: {
          ...param(() => undefined),
          get value() {
            return tone.hz;
          },
          set value(v: number) {
            tone.hz = v;
          },
        },
        connect: () => undefined,
        start: (t = 0) => void (tone.at = t),
        stop: (t = 0) => void (tone.until = t),
      };
    },
    createGain: () => {
      const i = peaks.push(0) - 1;
      return { gain: param((v) => void (peaks[i] = Math.max(peaks[i], v))), connect: () => undefined };
    },
  };
  return { ctx, tones, peaks, resume };
}

function armed(opts: { muted?: boolean } = {}) {
  const fake = fakeContext();
  const foley = new Foley({ ...opts, createContext: () => fake.ctx });
  foley.arm();
  return { foley, ...fake };
}

afterEach(() => vi.unstubAllGlobals());

describe("telephony frequencies", () => {
  it("uses the North American 440 + 480 Hz ring as a gentle double burst", () => {
    expect(RING_HZ).toEqual([440, 480]);
    for (const [on, off] of RING_BURSTS) expect(off).toBeGreaterThan(on);
    expect(RING_BURSTS[1][0]).toBeGreaterThan(RING_BURSTS[0][1]);
  });

  it("chimes on a perfect fifth and keeps every cue quiet", () => {
    expect(CHIME_HZ).toEqual([880, 1318.51]);
    expect(CHIME_HZ[1] / CHIME_HZ[0]).toBeCloseTo(1.5, 1);
    expect(DTMF_TONE_MS).toBeGreaterThanOrEqual(40); // ITU-T Q.24 minimum
    for (const peak of Object.values(FOLEY_GAIN)) expect(peak).toBeLessThanOrEqual(0.06);
  });

  it("plays each cue as sine oscillators at those frequencies", () => {
    const { foley, tones, peaks } = armed();
    expect(foley.ring()).toBe(true);
    expect(tones.map((t) => t.hz)).toEqual([440, 480, 440, 480]);
    expect(tones.map((t) => t.at)).toEqual([10, 10, 10.62, 10.62]);

    tones.length = 0;
    expect(foley.dtmf("5")).toBe(true);
    expect(tones.map((t) => t.hz)).toEqual(DTMF_FREQUENCIES["5"]);
    expect(tones[0].until - tones[0].at).toBeCloseTo(DTMF_TONE_MS / 1000 + 0.02);

    tones.length = 0;
    expect(foley.chime()).toBe(true);
    expect(tones.map((t) => t.hz)).toEqual([...CHIME_HZ]);
    expect(tones[1].at - tones[0].at).toBeCloseTo(CHIME_GAP_S);
    expect(tones.every((t) => t.type === "sine")).toBe(true);
    expect(Math.max(...peaks)).toBe(FOLEY_GAIN.dtmf);
  });

  it("ignores keys that have no DTMF pair", () => {
    const { foley, tones } = armed();
    expect(foley.dtmf("A")).toBe(false);
    expect(tones).toHaveLength(0);
  });
});

describe("user-gesture gating", () => {
  it("creates no AudioContext and plays nothing until armed", () => {
    const create = vi.fn(() => fakeContext().ctx);
    const foley = new Foley({ createContext: create });
    expect([foley.ring(), foley.dtmf("1"), foley.chime()]).toEqual([false, false, false]);
    expect(create).not.toHaveBeenCalled();
    expect(foley.arm()).toBe(true);
    expect(foley.arm()).toBe(true);
    expect(create).toHaveBeenCalledTimes(1);
    expect(foley.ring()).toBe(true);
  });

  it("resumes a suspended context", () => {
    const { ctx, resume } = fakeContext("suspended");
    new Foley({ createContext: () => ctx }).arm();
    expect(resume).toHaveBeenCalled();
  });

  it("arms only from trusted events and detaches on cleanup", () => {
    const listeners = new Map<string, (e: Event) => void>();
    const target = {
      addEventListener: (type: string, fn: unknown) => void listeners.set(type, fn as (e: Event) => void),
      removeEventListener: (type: string) => void listeners.delete(type),
    };
    const foley = { arm: vi.fn(() => true) };
    const cleanup = armOnGesture(target, foley);
    expect([...listeners.keys()]).toEqual([...GESTURE_EVENTS]);
    listeners.get("pointerdown")!({ isTrusted: false } as Event);
    expect(foley.arm).not.toHaveBeenCalled();
    listeners.get("keydown")!({ isTrusted: true, key: "Escape" } as unknown as Event); // no user activation
    expect(foley.arm).not.toHaveBeenCalled();
    listeners.get("keydown")!({ isTrusted: true } as Event);
    expect(foley.arm).toHaveBeenCalledTimes(1);
    cleanup();
    expect(listeners.size).toBe(0);
  });

  it("stays silent where there is no Web Audio (tests, server rendering)", () => {
    const foley = new Foley();
    expect(foley.arm()).toBe(false);
    expect([foley.armed, foley.ring()]).toEqual([false, false]);
  });
});

describe("mute flag", () => {
  it("is on for tones by default and silences every cue when muted", () => {
    expect(DEFAULT_TONES_MUTED).toBe(false);
    const { foley, tones } = armed({ muted: true });
    expect([foley.play("ring"), foley.play("dtmf", "1"), foley.play("chime")]).toEqual([false, false, false]);
    expect(tones).toHaveLength(0);
    foley.setMuted(false);
    expect([foley.play("ring"), foley.play("dtmf", "1"), foley.play("chime")]).toEqual([true, true, true]);
  });
});

describe("zero OS speech", () => {
  const speech = () => ({ speak: vi.fn(), cancel: vi.fn() });

  it("never reaches speechSynthesis while playing any cue", () => {
    let reads = 0;
    const { ctx } = fakeContext();
    vi.stubGlobal("window", {
      AudioContext: function () {
        return ctx;
      },
      get speechSynthesis() {
        reads++;
        return speech();
      },
    });
    const foley = new Foley();
    expect(foley.arm()).toBe(true);
    expect([foley.ring(), foley.dtmf("2"), foley.chime()]).toEqual([true, true, true]);
    expect(reads).toBe(0);
  });

  it("has no speech API in the foley, replay or SBAR sources", () => {
    for (const file of ["foley.ts", "demo.ts", "sbar.ts"]) {
      const code = readFileSync(new URL(file, import.meta.url), "utf8").replace(/\/\*[\s\S]*?\*\/|\/\/[^\n]*/g, "");
      expect(code, file).not.toMatch(/speechSynthesis|SpeechSynthesisUtterance/);
    }
  });

  it("the console opens with OS Voice: Off and never speaks on load", () => {
    const synth = speech();
    vi.stubGlobal("window", { location: { search: "?demo=1", protocol: "http:", host: "pawline.test" }, speechSynthesis: synth });
    vi.stubGlobal("localStorage", { getItem: () => null, setItem: () => undefined });
    const out = renderToStaticMarkup(createElement(App));
    expect(out).toContain("OS Voice: Off");
    expect(out).toContain("Demo Call");
    expect(synth.speak).not.toHaveBeenCalled();
  });
});

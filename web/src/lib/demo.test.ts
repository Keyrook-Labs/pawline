import { afterEach, describe, expect, it, vi } from "vitest";
import {
  CUES, DEMO_CUT_IN, DEMO_PIN, DEMO_REPORT, DEMO_TIMING, MOCHI_CUT_IN, MOCHI_PIN, MOCHI_REPORT, SCENARIOS, demoScenario,
  demoSessionId, isDemoRequested, isDemoSession, relayPath, runDemoReplay, type DemoDriver, type DemoTab,
} from "./demo";
import { randomSessionId } from "./format";
import { SimRelay, interruptIfSpeaking } from "./relay";
import { SimSpeaker } from "./speech";

/** Fake line: simulated clock, speech that takes real time, and server state that follows the frames. */
function fakeLine(opts: { answerOk?: boolean; pinReplyMs?: number; rev1SpeechMs?: number; pin?: string; vetSilent?: boolean } = {}) {
  const log: string[] = [];
  const state = {
    now: 0, speakUntil: 0, digits: "", verified: false, revision: 0, midSentenceAtBargeIn: null as boolean | null,
    handoff: null as string | null, acceptedAt: null as number | null, bridgedAt: null as number | null,
  };
  const speak = (ms: number) => (state.speakUntil = state.now + ms);
  const d: DemoDriver = {
    answer: async () => {
      log.push("answer");
      speak(13_000); // greeting
      return opts.answerOk ?? true;
    },
    key: (digit) => {
      log.push(`key:${digit}`);
      state.speakUntil = state.now; // DTMF cuts in on the greeting
      state.digits += digit;
      if (state.digits === (opts.pin ?? DEMO_PIN)) {
        state.verified = true;
        speak(opts.pinReplyMs ?? 11_000);
      }
    },
    say: (text) => {
      log.push(`say:${text}`);
      state.revision = Math.max(state.revision, 1);
      speak(opts.rev1SpeechMs ?? 27_000);
    },
    bargeIn: (text) => {
      state.midSentenceAtBargeIn = state.now < state.speakUntil;
      log.push(`barge:${text}`);
      state.revision = 2;
      state.handoff = "bridging"; // Rev 2 is critical: the relay ends and Twilio starts dialing the vet
      state.bridgedAt = state.now;
      speak(20_000);
    },
    handoffStatus: () => state.handoff,
    vetAccepts: () => {
      log.push("vet:accept");
      state.acceptedAt = state.now;
      if (!opts.vetSilent) state.handoff = "vet_accepted";
    },
    showTab: (t: DemoTab) => log.push(`tab:${t}`),
    cue: (n) => log.push(`cue:${n}`),
    speaking: () => state.now < state.speakUntil,
    pinVerified: () => state.verified,
    revision: () => state.revision,
    sleep: async (ms) => {
      state.now += ms;
    },
  };
  return { d, log, state };
}

afterEach(() => vi.unstubAllGlobals());

describe("?demo=1 gating", () => {
  it("only the exact demo=1 flag starts the replay", () => {
    expect(isDemoRequested("?demo=1")).toBe(true);
    expect(isDemoRequested("?tab=handoff&demo=1")).toBe(true);
    for (const q of ["", "?demo=0", "?demo=true", "?demo=", "?demo=11", "?Demo=1", "?tab=care"]) expect(isDemoRequested(q)).toBe(false);
  });

  it("the relay path adds demo=1 only for replays", () => {
    expect(relayPath(true)).toBe("/ws/relay?sim=1&demo=1");
    expect(relayPath(false)).toBe("/ws/relay?sim=1");
  });
});

describe("?demo=2 · Mochi, cat, Easter lily", () => {
  it("each flag selects its own case", () => {
    expect(demoScenario("?demo=1")).toBe("biscuit");
    expect(demoScenario("?demo=2")).toBe("mochi");
    expect(isDemoRequested("?demo=2")).toBe(true);
    for (const q of ["", "?demo=3", "?demo=mochi", "?demo=22"]) expect(demoScenario(q)).toBeNull();
    expect(relayPath("2")).toBe("/ws/relay?sim=1&demo=2");
    expect(relayPath("1")).toBe("/ws/relay?sim=1&demo=1");
  });

  it("scripts PIN 6280, the lily report and a bilingual vase-water barge-in", () => {
    const m = SCENARIOS.mochi;
    expect([m.pet, m.species, m.subject, m.pin]).toEqual(["Mochi", "cat", "Easter lily", "6280"]);
    expect([m.pin, m.report, m.cutIn]).toEqual([MOCHI_PIN, MOCHI_REPORT, MOCHI_CUT_IN]);
    expect(MOCHI_REPORT).toMatch(/Easter lily/);
    expect(MOCHI_CUT_IN).toMatch(/^¡Espera! Wait.*licked.*lily vase.*thirty minutes ago/);
    expect(m.cues.map((c) => c.step)).toEqual([1, 2, 3]);
    expect(m.cues[0].label).toBe("Key PIN 6280");
    expect(m.cues[2].label).toContain("vase water");
    // tests/test_pawline.py parses these as plain double-quoted literals.
    for (const s of [MOCHI_PIN, MOCHI_REPORT, MOCHI_CUT_IN]) expect(s).not.toContain('"');
  });

  it("runs the same guided replay, mid-sentence barge-in included, in about 25-30 s", async () => {
    const { d, log, state } = fakeLine({ pin: MOCHI_PIN });
    expect(await runDemoReplay(d, new AbortController().signal, undefined, SCENARIOS.mochi)).toBe("complete");
    expect(log.filter((l) => !l.startsWith("cue:"))).toEqual([
      "tab:care", "answer", ...[...MOCHI_PIN].map((x) => `key:${x}`), `say:${MOCHI_REPORT}`, "tab:transcript", `barge:${MOCHI_CUT_IN}`,
      "tab:handoff", "vet:accept",
    ]);
    expect(state.midSentenceAtBargeIn).toBe(true);
    expect(state.now).toBeGreaterThanOrEqual(20_000);
    expect(state.now).toBeLessThanOrEqual(30_000);
  });
});

describe("the replay's last step: the vet presses 1", () => {
  it("waits on the Rev 2 transfer, lets the vet hear the whisper, then accepts", async () => {
    const { d, state } = fakeLine();
    expect(await runDemoReplay(d, new AbortController().signal)).toBe("complete");
    expect(state.handoff).toBe("vet_accepted");
    expect(state.acceptedAt! - state.bridgedAt!).toBeGreaterThanOrEqual(2000);
  });

  it("never reports completion while the transfer is still only ringing", async () => {
    const { d, state } = fakeLine({ vetSilent: true });
    expect(await runDemoReplay(d, new AbortController().signal)).toBe("failed");
    expect(state.handoff).toBe("bridging");
  });
});

describe("demo session isolation", () => {
  it("replays get a fresh SIM-DEMO capability id, never a visitor id", () => {
    const a = demoSessionId();
    const b = demoSessionId();
    expect(a).toMatch(/^SIM-DEMO-[0-9a-f]{24}$/);
    expect(a).not.toBe(b);
    expect(isDemoSession(a)).toBe(true);
    expect(isDemoSession(randomSessionId())).toBe(false);
    expect(isDemoSession(null)).toBe(false);
    expect(demoSessionId((bytes) => bytes.fill(0xab))).toBe("SIM-DEMO-" + "ab".repeat(12));
  });

  it("SimRelay opens the demo relay and labels the setup frame", async () => {
    const sockets: { url: string; sent: string[] }[] = [];
    class FakeWS {
      static OPEN = 1;
      readyState = 1;
      sent: string[] = [];
      onopen: (() => void) | null = null;
      onerror: (() => void) | null = null;
      onclose: (() => void) | null = null;
      onmessage: ((ev: { data: string }) => void) | null = null;
      constructor(readonly url: string) {
        sockets.push(this);
        queueMicrotask(() => this.onopen?.());
      }
      send(data: string) {
        this.sent.push(data);
      }
      close() {}
    }
    vi.stubGlobal("WebSocket", FakeWS);
    const handlers = { onText: () => undefined, onLanguage: () => undefined, onEnd: () => undefined, onClose: () => undefined };
    const id = demoSessionId();
    await new SimRelay("ws://pawline.test", id, handlers, true).connect();
    await new SimRelay("ws://pawline.test", randomSessionId(), handlers).connect();
    expect(sockets.map((s) => s.url)).toEqual(["ws://pawline.test/ws/relay?sim=1&demo=1", "ws://pawline.test/ws/relay?sim=1"]);
    const setup = JSON.parse(sockets[0].sent[0]);
    expect(setup).toMatchObject({ type: "setup", callSid: id, customParameters: { mode: "demo" } });
    expect(JSON.parse(sockets[1].sent[0]).customParameters.mode).toBe("sim");
  });
});

describe("guided replay script", () => {
  it("drives PIN → report → mid-sentence bilingual barge-in → handoff tab, in order", async () => {
    const { d, log, state } = fakeLine();
    const result = await runDemoReplay(d, new AbortController().signal);
    expect(result).toBe("complete");
    const steps = log.filter((l) => !l.startsWith("cue:"));
    expect(steps).toEqual([
      "tab:care", "answer", ...[...DEMO_PIN].map((x) => `key:${x}`), `say:${DEMO_REPORT}`, "tab:transcript", `barge:${DEMO_CUT_IN}`, "tab:handoff",
      "vet:accept",
    ]);
    expect(log.filter((l) => l.startsWith("cue:"))).toEqual(["cue:1", "cue:2", "cue:3"]);
    expect(state.midSentenceAtBargeIn).toBe(true);
  });

  it("the whole crisis plays out in roughly 25–30 seconds", async () => {
    const { d, state } = fakeLine();
    await runDemoReplay(d, new AbortController().signal);
    expect(state.now).toBeGreaterThanOrEqual(20_000);
    expect(state.now).toBeLessThanOrEqual(30_000);
  });

  it("waits for the PIN reply to finish before reporting, with a hard cap", async () => {
    const { d, log, state } = fakeLine({ pinReplyMs: 60_000 });
    await runDemoReplay(d, new AbortController().signal);
    expect(log).toContain(`say:${DEMO_REPORT}`);
    expect(state.now).toBeLessThan(DEMO_TIMING.greetMs + 4 * DEMO_TIMING.keyGapMs + DEMO_TIMING.pinReplyLimitMs + 15_000);
  });

  it("toggling off mid-replay stops it cleanly", async () => {
    const { d, log } = fakeLine();
    const ac = new AbortController();
    const key = d.key;
    d.key = (digit) => {
      key(digit);
      if (digit === DEMO_PIN[1]) ac.abort();
    };
    expect(await runDemoReplay(d, ac.signal)).toBe("cancelled");
    expect(log.some((l) => l.startsWith("say:") || l.startsWith("barge:"))).toBe(false);
    expect(log.filter((l) => l.startsWith("key:"))).toHaveLength(2);
  });

  it("reports failure when the relay can't be reached and never runs pre-aborted", async () => {
    const failing = fakeLine({ answerOk: false });
    expect(await runDemoReplay(failing.d, new AbortController().signal)).toBe("failed");
    expect(failing.log).toEqual(["tab:care", "answer"]);
    const ac = new AbortController();
    ac.abort();
    const idle = fakeLine();
    expect(await runDemoReplay(idle.d, ac.signal)).toBe("cancelled");
    expect(idle.log).toEqual([]);
  });

  it("cues and script stay in parity with the backend replay test", () => {
    expect(DEMO_PIN).toBe("2409");
    expect(CUES[0].label).toContain(DEMO_PIN);
    expect(DEMO_REPORT).toMatch(/three bars of 70% dark chocolate/);
    expect(DEMO_CUT_IN).toMatch(/^¡Espera! Wait/);
    // tests/test_pawline.py parses these as plain double-quoted literals.
    for (const s of [DEMO_PIN, DEMO_REPORT, DEMO_CUT_IN]) expect(s).not.toContain('"');
  });
});

describe("/ws/relay replay parity", () => {
  // Server replies at their real length, so speech takes as long as it does on the line.
  const GREETING =
    "Pawline pet emergency line. I'm an educational triage aid, and a licensed vet makes the final call. " +
    "Enter your 4-digit clinic PIN, or tell me what your pet ate. Para español, diga español.";
  const PIN_REPLY =
    "Thanks, Maya. I have Biscuit, your 39.7-pound golden retriever, 11 months old, and I see a sulfa drug allergy on file. " +
    "What did he eat, how much, and about when?";
  const REV1 =
    "Three bars of 70% dark chocolate is about 1026 milligrams of theobromine, which works out to 57.0 milligrams per kilogram " +
    "for Biscuit at 18.0 kilos. That's in the cardiac range, so Biscuit needs to be seen at an emergency vet now.";

  it("the browser sends the same frames, in the same order, as the backend replay test", async () => {
    let now = 0;
    const speaker = new SimSpeaker({ synth: null, now: () => now });
    const sent: Record<string, unknown>[] = [];
    const server = { digits: "", verified: false, revision: 0, accepted: false };

    class FakeRelayWS {
      static OPEN = 1;
      readyState = 1;
      onopen: (() => void) | null = null;
      onerror: (() => void) | null = null;
      onclose: (() => void) | null = null;
      onmessage: ((ev: { data: string }) => void) | null = null;
      constructor() {
        queueMicrotask(() => this.onopen?.());
      }
      reply(token: string) {
        this.onmessage?.({ data: JSON.stringify({ type: "text", token, last: true, lang: "en-US" }) });
      }
      send(data: string) {
        const frame = JSON.parse(data);
        sent.push(frame);
        if (frame.type === "setup") this.reply(GREETING);
        if (frame.type === "dtmf" && (server.digits += frame.digit) === DEMO_PIN) {
          server.verified = true;
          this.reply(PIN_REPLY);
        }
        if (frame.type === "prompt") this.reply(++server.revision === 1 ? REV1 : "Understood.");
      }
      close() {}
    }
    vi.stubGlobal("WebSocket", FakeRelayWS);

    const relay = new SimRelay("ws://pawline.test", demoSessionId(), {
      onText: (token, last, lang) => speaker.push(token, last, lang),
      onLanguage: () => undefined,
      onEnd: () => undefined,
      onClose: () => undefined,
    }, true);
    // The same wiring App.tsx uses: cut the agent off first, then send.
    const speak = (text: string) => {
      interruptIfSpeaking(speaker, relay);
      relay.prompt(text, "en-US");
    };
    const driver: DemoDriver = {
      answer: async () => {
        await relay.connect();
        return true;
      },
      key: (digit) => {
        interruptIfSpeaking(speaker, relay);
        relay.dtmf(digit);
      },
      say: speak,
      bargeIn: speak,
      showTab: () => undefined,
      cue: () => undefined,
      speaking: () => speaker.speaking,
      pinVerified: () => server.verified,
      revision: () => server.revision,
      handoffStatus: () => (server.revision >= 2 ? (server.accepted ? "vet_accepted" : "bridging") : null),
      vetAccepts: () => {
        server.accepted = true;
      },
      sleep: async (ms) => {
        now += ms;
      },
    };

    expect(await runDemoReplay(driver, new AbortController().signal)).toBe("complete");
    // REPLAY_FRAMES in tests/test_pawline.py
    expect(sent.map((f) => f.type)).toEqual(["setup", "interrupt", "dtmf", "dtmf", "dtmf", "dtmf", "prompt", "interrupt", "prompt"]);
    expect(sent.filter((f) => f.type === "dtmf").map((f) => f.digit).join("")).toBe(DEMO_PIN);
    expect(sent.filter((f) => f.type === "prompt").map((f) => f.voicePrompt)).toEqual([DEMO_REPORT, DEMO_CUT_IN]);

    const [onGreeting, onRev1] = sent.filter((f) => f.type === "interrupt");
    expect(GREETING.startsWith(String(onGreeting.utteranceUntilInterrupt))).toBe(true);
    // The caller heard the opening of Rev 1 and none of the advice that followed.
    expect(String(onRev1.utteranceUntilInterrupt)).toMatch(/^Three bars of 70% dark chocolate/);
    expect(REV1.startsWith(String(onRev1.utteranceUntilInterrupt))).toBe(true);
    expect(String(onRev1.utteranceUntilInterrupt).length).toBeLessThan(REV1.length / 2);
  });
});

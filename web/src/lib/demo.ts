/**
 * Guided triage replays: `?demo=1` (Biscuit, dog, chocolate), `?demo=2` (Mochi, cat, Easter lily),
 * or the case switcher plus the `Demo Call ▶` button.
 *
 * The replay is not a recording: it drives the live `/ws/relay?sim=1&demo=1` socket with the same
 * ConversationRelay frames a caller would produce (DTMF PIN, a spoken report, then a mid-sentence
 * barge-in). It ends with the simulated vet hearing the Rev 2 whisper and pressing 1, through the same
 * server state machine Twilio drives. The backend gives demo sessions their own in-memory store, so a
 * replay never touches visitor sessions, case numbers or the operator's live feeds.
 *
 * tests/test_pawline.py reads the DEMO_* and MOCHI_* strings from this file and replays them against
 * /ws/relay to prove parity, so keep them plain string literals.
 */

import { transferPhase } from "./transfer";

export const DEMO_PIN = "2409";
export const DEMO_REPORT = "Biscuit just ate three bars of 70% dark chocolate about 15 minutes ago.";
export const DEMO_CUT_IN = "¡Espera! Wait — it was baking chocolate, not the dark bars. Four squares, and he's shaking!";

export const MOCHI_PIN = "6280";
export const MOCHI_REPORT = "Mochi just chewed a petal off the Easter lily on our table!";
export const MOCHI_CUT_IN = "¡Espera! Wait — she also licked the water in the lily vase, about thirty minutes ago!";

export interface Cue {
  step: number;
  label: string;
  detail: string;
}

export type ScenarioId = "biscuit" | "mochi";
/** `?demo=` value, used on the page URL and on the relay socket. */
export type DemoFlag = "1" | "2";

export interface DemoScenario {
  id: ScenarioId;
  flag: DemoFlag;
  pet: string;
  species: "dog" | "cat";
  subject: string;
  pin: string;
  report: string;
  cutIn: string;
  cues: Cue[];
}

export const SCENARIOS: Record<ScenarioId, DemoScenario> = {
  biscuit: {
    id: "biscuit",
    flag: "1",
    pet: "Biscuit",
    species: "dog",
    subject: "chocolate",
    pin: DEMO_PIN,
    report: DEMO_REPORT,
    cutIn: DEMO_CUT_IN,
    cues: [
      { step: 1, label: `Key PIN ${DEMO_PIN}`, detail: "DTMF during greeting" },
      { step: 2, label: "Report ingestion", detail: "3 bars 70% dark" },
      { step: 3, label: "Cut in: baking chocolate + shaking", detail: "barge-in → Rev 2" },
    ],
  },
  mochi: {
    id: "mochi",
    flag: "2",
    pet: "Mochi",
    species: "cat",
    subject: "Easter lily",
    pin: MOCHI_PIN,
    report: MOCHI_REPORT,
    cutIn: MOCHI_CUT_IN,
    cues: [
      { step: 1, label: `Key PIN ${MOCHI_PIN}`, detail: "DTMF during greeting" },
      { step: 2, label: "Report lily chewing", detail: "one Easter lily petal" },
      { step: 3, label: "Cut in: she licked the vase water", detail: "barge-in → Rev 2 → ER vet" },
    ],
  },
};

/** The default (Biscuit) walkthrough. */
export const CUES: Cue[] = SCENARIOS.biscuit.cues;

export type DemoTab = "care" | "transcript" | "handoff" | "audit";

/** Only the exact `demo=1` / `demo=2` flags autoplay; anything else (`demo=true`, `demo=0`) is ignored. */
export function demoScenario(search: string): ScenarioId | null {
  const flag = new URLSearchParams(search).get("demo");
  return Object.values(SCENARIOS).find((s) => s.flag === flag)?.id ?? null;
}

export function isDemoRequested(search: string): boolean {
  return demoScenario(search) !== null;
}

/** Fresh capability id for a replay. `SIM-DEMO-` tells the server to isolate it. */
export function demoSessionId(fill: (bytes: Uint8Array<ArrayBuffer>) => void = (b) => void crypto.getRandomValues(b)): string {
  const bytes = new Uint8Array(12);
  fill(bytes);
  return "SIM-DEMO-" + Array.from(bytes, (b) => b.toString(16).padStart(2, "0")).join("");
}

export function isDemoSession(sessionId: string | null | undefined): boolean {
  return !!sessionId && sessionId.startsWith("SIM-DEMO-");
}

/** Relay path for the browser line; a replay adds its `demo=` flag so the server uses a throwaway store. */
export function relayPath(demo: boolean | DemoFlag): string {
  return demo ? `/ws/relay?sim=1&demo=${demo === true ? "1" : demo}` : "/ws/relay?sim=1";
}

/** Milestones of the replay, in order. Each waits on live relay state, never on a fixed script. */
export const DEMO_TIMING = {
  greetMs: 2000, // let the greeting start before keying the PIN (DTMF is accepted mid-speech)
  keyGapMs: 260,
  pinReplyLimitMs: 13_000,
  caseLimitMs: 6000,
  rev1HeardMs: 4600, // how long the caller listens to Rev 1 before cutting in
  transcriptLeadMs: 1100, // show the transcript just before the cut-in so the rollback is visible
  rev2LimitMs: 6000,
  rollbackHoldMs: 800, // the handoff tab, "Bridging (Whispering Rev 2 to Vet)"
  whisperMs: 2200, // the vet listens before pressing 1
  acceptLimitMs: 6000,
} as const;

export interface DemoDriver {
  answer(): Promise<boolean>;
  key(digit: string): void;
  say(text: string): void;
  /** Cut in on the agent mid-sentence, then speak (interrupt frame + prompt). */
  bargeIn(text: string): void;
  showTab(tab: DemoTab): void;
  cue(step: number): void;
  speaking(): boolean;
  pinVerified(): boolean;
  revision(): number;
  /** The transfer's status, or null before there is one. */
  handoffStatus(): string | null;
  /** The simulated vet presses 1. */
  vetAccepts(): void;
  sleep(ms: number): Promise<void>;
}

export type DemoResult = "complete" | "cancelled" | "failed";

/** Runs a ~25 s guided replay. Resolves early with "cancelled" once `signal` aborts. */
export async function runDemoReplay(
  d: DemoDriver,
  signal: AbortSignal,
  t: typeof DEMO_TIMING = DEMO_TIMING,
  scenario: DemoScenario = SCENARIOS.biscuit,
): Promise<DemoResult> {
  const live = () => !signal.aborted;
  const pause = async (ms: number) => {
    if (live()) await d.sleep(ms);
    return live();
  };
  const waitFor = async (ok: () => boolean, limitMs: number, stepMs = 100) => {
    for (let waited = 0; live() && !ok() && waited < limitMs; waited += stepMs) await d.sleep(stepMs);
    return live();
  };

  if (!live()) return "cancelled";
  d.showTab("care");
  if (!(await d.answer())) return live() ? "failed" : "cancelled";

  // 1 · Keypad PIN during the greeting.
  if (!(await pause(t.greetMs))) return "cancelled";
  d.cue(1);
  for (const digit of scenario.pin) {
    if (!live()) return "cancelled";
    d.key(digit);
    if (!(await pause(t.keyGapMs))) return "cancelled";
  }
  if (!(await waitFor(() => d.pinVerified() && !d.speaking(), t.pinReplyLimitMs))) return "cancelled";

  // 2 · Report the exposure → deterministic triage, Rev 1, ER route.
  if (!(await pause(400))) return "cancelled";
  d.cue(2);
  d.say(scenario.report);
  if (!(await waitFor(() => d.revision() >= 1, t.caseLimitMs))) return "cancelled";

  // 3 · Mid-sentence bilingual correction → rollback, Rev 2, SBAR + SMS + handoff.
  if (!(await pause(t.rev1HeardMs - t.transcriptLeadMs))) return "cancelled";
  d.showTab("transcript");
  if (!(await pause(t.transcriptLeadMs))) return "cancelled";
  d.cue(3);
  d.bargeIn(scenario.cutIn);
  if (!(await waitFor(() => d.revision() >= 2, t.rev2LimitMs))) return "cancelled";
  if (!(await pause(t.rollbackHoldMs))) return "cancelled";
  d.showTab("handoff");

  // 4 · The vet hears the Rev 2 whisper and presses 1. Only then is the handoff done.
  if (!(await waitFor(() => d.handoffStatus() !== null, t.acceptLimitMs))) return "cancelled";
  if (d.handoffStatus() === null) return "failed";
  if (!(await pause(t.whisperMs))) return "cancelled";
  d.vetAccepts();
  const accepted = () => {
    const p = transferPhase(d.handoffStatus());
    return p === "accepted" || p === "connected";
  };
  if (!(await waitFor(accepted, t.acceptLimitMs))) return "cancelled";
  return d.revision() >= 2 && accepted() ? "complete" : "failed";
}

export const sleep = (ms: number) => new Promise<void>((r) => setTimeout(r, ms));

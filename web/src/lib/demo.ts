/**
 * Guided triage replay (`?demo=1` or the `Demo Call ▶` button).
 *
 * The replay is not a recording: it drives the live `/ws/relay?sim=1&demo=1` socket with the same
 * ConversationRelay frames a caller would produce (DTMF PIN, a spoken report, then a mid-sentence
 * barge-in). The backend gives demo sessions their own in-memory store, so a replay never touches
 * visitor sessions, case numbers or the operator's `live` feed.
 *
 * tests/test_pawline.py reads DEMO_PIN, DEMO_REPORT and DEMO_CUT_IN from this file and replays them
 * against /ws/relay to prove parity, so keep them plain string literals.
 */

export const DEMO_PIN = "2409";
export const DEMO_REPORT = "Biscuit just ate three bars of 70% dark chocolate about 15 minutes ago.";
export const DEMO_CUT_IN = "¡Espera! Wait — it was baking chocolate, not the dark bars. Four squares, and he's shaking!";

export interface Cue {
  step: number;
  label: string;
  detail: string;
}

export const CUES: Cue[] = [
  { step: 1, label: `Key PIN ${DEMO_PIN}`, detail: "DTMF during greeting" },
  { step: 2, label: "Report ingestion", detail: "3 bars 70% dark" },
  { step: 3, label: "Cut in: baking chocolate + shaking", detail: "barge-in → Rev 2" },
];

export type DemoTab = "care" | "transcript" | "handoff" | "audit";

/** Only the exact `demo=1` flag autoplays; anything else (`demo=true`, `demo=0`) is ignored. */
export function isDemoRequested(search: string): boolean {
  return new URLSearchParams(search).get("demo") === "1";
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

/** Relay path for the browser line; the replay adds `demo=1` so the server uses a throwaway store. */
export function relayPath(demo: boolean): string {
  return demo ? "/ws/relay?sim=1&demo=1" : "/ws/relay?sim=1";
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
  rollbackHoldMs: 2800,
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
  sleep(ms: number): Promise<void>;
}

export type DemoResult = "complete" | "cancelled" | "failed";

/** Runs the ~25 s guided replay. Resolves early with "cancelled" once `signal` aborts. */
export async function runDemoReplay(d: DemoDriver, signal: AbortSignal, t: typeof DEMO_TIMING = DEMO_TIMING): Promise<DemoResult> {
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
  for (const digit of DEMO_PIN) {
    if (!live()) return "cancelled";
    d.key(digit);
    if (!(await pause(t.keyGapMs))) return "cancelled";
  }
  if (!(await waitFor(() => d.pinVerified() && !d.speaking(), t.pinReplyLimitMs))) return "cancelled";

  // 2 · Report the ingestion → deterministic mg/kg, Rev 1, ER route.
  if (!(await pause(400))) return "cancelled";
  d.cue(2);
  d.say(DEMO_REPORT);
  if (!(await waitFor(() => d.revision() >= 1, t.caseLimitMs))) return "cancelled";

  // 3 · Mid-sentence bilingual correction → rollback, Rev 2 critical, SBAR + SMS + handoff.
  if (!(await pause(t.rev1HeardMs - t.transcriptLeadMs))) return "cancelled";
  d.showTab("transcript");
  if (!(await pause(t.transcriptLeadMs))) return "cancelled";
  d.cue(3);
  d.bargeIn(DEMO_CUT_IN);
  if (!(await waitFor(() => d.revision() >= 2, t.rev2LimitMs))) return "cancelled";
  if (!(await pause(t.rollbackHoldMs))) return "cancelled";
  d.showTab("handoff");
  return d.revision() >= 2 ? "complete" : "failed";
}

export const sleep = (ms: number) => new Promise<void>((r) => setTimeout(r, ms));

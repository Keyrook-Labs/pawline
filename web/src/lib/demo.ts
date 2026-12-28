export const DEMO_PIN = "3104";
export const DEMO_REPORT = "Biscuit just ate half a bar of 70% dark chocolate about 15 minutes ago.";
export const DEMO_CUT_IN = "Wait — he actually ate TWO bars, not half a bar, and he's shaking!";

export interface Cue {
  step: number;
  label: string;
  detail: string;
}

export const CUES: Cue[] = [
  { step: 1, label: "Key PIN 3104", detail: "DTMF during greeting" },
  { step: 2, label: "Report ingestion", detail: "½ bar 70% dark" },
  { step: 3, label: "Cut in: two bars + shaking", detail: "barge-in → Rev 2" },
];

export const sleep = (ms: number) => new Promise<void>((r) => setTimeout(r, ms));

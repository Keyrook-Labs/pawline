/**
 * The 4-step clinical journey shown above the console:
 * 1 Species & Intake → 2 Toxin / Dose Eval → 3 Barge-in Re-check → 4 ER SBAR Handoff.
 *
 * Pure function of the server snapshot, so the bar can never claim a step the engine hasn't done.
 */
import type { Assessment, CaseData, Handoff, Pet, Snapshot } from "./types";

export type StepKey = "intake" | "eval" | "recheck" | "handoff";
export type StepState = "done" | "current" | "upcoming" | "skipped";

export interface JourneyStep {
  n: number;
  key: StepKey;
  label: string;
  detail: string;
  state: StepState;
}

export const JOURNEY_LABELS: Record<StepKey, string> = {
  intake: "Species & Intake",
  eval: "Toxin / Dose Eval",
  recheck: "Barge-in Re-check",
  handoff: "ER SBAR Handoff",
};

export interface JourneyInput {
  pet: Pet | null;
  slots?: Snapshot["slots"];
  assessment: Assessment | null;
  caseData: CaseData | null;
  handoff: Handoff | null;
  transferPending?: boolean;
}

const titleCase = (s: string) => s.charAt(0).toUpperCase() + s.slice(1);

export function journeySteps({ pet, slots, assessment: a, caseData: c, handoff, transferPending }: JourneyInput): JourneyStep[] {
  const species = c?.species ?? a?.species ?? pet?.species ?? slots?.species ?? null;
  const kg = c?.weightKg ?? a?.weightKg ?? pet?.weightKg ?? slots?.weightKg ?? null;
  // A dose-independent toxin opens a case without a weight, so a case always completes intake.
  const intake = !!c || (!!species && kg !== null);
  const evaluated = !!a && !!c;
  const rechecked = (c?.revision ?? 0) >= 2;
  const handedOff = !!handoff;
  const needsEr = c?.tier === "URGENT_ER" || c?.tier === "CRITICAL_ER";

  const step = (n: number, key: StepKey, state: StepState, detail: string): JourneyStep => ({ n, key, label: JOURNEY_LABELS[key], state, detail });

  // The bar has a fixed width at 1280px, so details stay short (journey.test.ts bounds them).
  const intakeDetail = [species ? titleCase(species) : null, kg !== null ? `${Math.round(kg * 10) / 10} kg` : null]
    .filter(Boolean)
    .join(" · ");
  const evalDetail = !evaluated ? "" : a.anyExposure || a.doseMgKg === null ? "Any exposure" : `${a.doseMgKg} mg/kg`;

  const recheck: StepState = rechecked ? "done" : handedOff ? "skipped" : evaluated ? "current" : "upcoming";

  let last: StepState = "upcoming";
  let lastDetail = "";
  if (handedOff) {
    last = "done";
    lastDetail = "Bridging";
  } else if (evaluated && !needsEr) {
    last = "skipped";
    lastDetail = "No ER visit";
  } else if (evaluated) {
    // The sheet exists from Rev 1. It becomes the current step once the re-check is behind us.
    if (rechecked) last = "current";
    lastDetail = transferPending ? "Vet next" : "Sheet ready";
  }

  return [
    step(1, "intake", intake ? "done" : "current", intakeDetail),
    step(2, "eval", evaluated ? "done" : intake ? "current" : "upcoming", evalDetail),
    step(3, "recheck", recheck, rechecked ? `Rev ${c!.revision}` : recheck === "current" ? "Listening" : ""),
    step(4, "handoff", last, lastDetail),
  ];
}

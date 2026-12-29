/**
 * The 4-step clinical journey shown above the console:
 * 1 Species & Intake → 2 Toxin / Dose Eval → 3 Barge-in Re-check → 4 ER SBAR Handoff.
 *
 * Pure function of the server snapshot, so the bar can never claim a step the engine hasn't done. The handoff is checked
 * off only once the vet has accepted: ringing the vet is not a handoff.
 */
import { transferPhase } from "./transfer";
import type { Assessment, CaseData, Handoff, Pet, RedFlag, Snapshot } from "./types";

export type StepKey = "intake" | "eval" | "recheck" | "handoff";
export type StepState = "done" | "current" | "upcoming" | "skipped" | "failed";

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
  redFlag?: RedFlag | null;
}

const titleCase = (s: string) => s.charAt(0).toUpperCase() + s.slice(1);

export function journeySteps(input: JourneyInput): JourneyStep[] {
  const { pet, slots, assessment: a, caseData: c, handoff, transferPending, redFlag } = input;
  const species = c?.species ?? a?.species ?? pet?.species ?? slots?.species ?? redFlag?.species ?? null;
  const kg = c?.weightKg ?? a?.weightKg ?? pet?.weightKg ?? slots?.weightKg ?? null;
  // A dose-independent toxin opens a case without a weight, so a case always completes intake. A red flag never waits.
  const intake = !!c || !!redFlag || (!!species && kg !== null);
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
  if (handoff) {
    const phase = transferPhase(handoff.status);
    last = phase === "connected" ? "done" : phase === "failed" ? "failed" : "current";
    lastDetail =
      handoff.status === "completed"
        ? "Completed"
        : phase === "connected"
          ? "Connected"
          : phase === "accepted"
            ? "Vet accepted"
            : phase === "failed"
              ? "Not connected"
              : "Bridging";
  } else if (evaluated && !needsEr) {
    last = "skipped";
    lastDetail = "No ER visit";
  } else if (evaluated) {
    // The sheet exists from Rev 1. It becomes the current step once the re-check is behind us.
    if (rechecked) last = "current";
    lastDetail = transferPending ? "Vet next" : "Sheet ready";
  }

  const redOnly = !!redFlag && !evaluated;
  return [
    step(1, "intake", intake ? "done" : "current", intakeDetail),
    step(2, "eval", evaluated ? "done" : redOnly ? "skipped" : intake ? "current" : "upcoming", redOnly ? "Red flag" : evalDetail),
    step(3, "recheck", recheck, rechecked ? `Rev ${c!.revision}` : recheck === "current" ? "Listening" : ""),
    step(4, "handoff", last, lastDetail),
  ];
}

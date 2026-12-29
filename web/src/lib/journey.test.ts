import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it } from "vitest";
import { JourneyBar } from "../components/JourneyBar";
import { journeySteps, type JourneyInput, type JourneyStep } from "./journey";
import fixture from "./replay.fixture.json";
import type { Assessment, CaseData, Handoff, Snapshot } from "./types";

// `replay.fixture.json` is the engine's own output (tests/test_pawline.py keeps it current).
type State = Pick<Snapshot, "pet" | "slots" | "assessment" | "case" | "revisions" | "handoff" | "transferPending">;
const CASES = fixture as unknown as Record<"biscuit" | "mochi", Record<"rev1" | "rev2", State>>;

const input = (s: State): JourneyInput => ({
  pet: s.pet, slots: s.slots, assessment: s.assessment, caseData: s.case, handoff: s.handoff, transferPending: s.transferPending,
});
const EMPTY: JourneyInput = { pet: null, assessment: null, caseData: null, handoff: null };
const states = (steps: JourneyStep[]) => steps.map((s) => s.state);
const details = (steps: JourneyStep[]) => steps.map((s) => s.detail);
const done = (steps: JourneyStep[]) => steps.filter((s) => s.state === "done").length;

describe("4-step clinical triage journey", () => {
  it("names the four steps in clinical order", () => {
    const steps = journeySteps(EMPTY);
    expect(steps.map((s) => `${s.n} ${s.label}`)).toEqual([
      "1 Species & Intake", "2 Toxin / Dose Eval", "3 Barge-in Re-check", "4 ER SBAR Handoff",
    ]);
    expect(states(steps)).toEqual(["current", "upcoming", "upcoming", "upcoming"]);
    expect(details(steps)).toEqual(["", "", "", ""]);
  });

  it("a verified PIN completes intake and moves to the dose", () => {
    const steps = journeySteps({ ...EMPTY, pet: CASES.mochi.rev1.pet });
    expect(states(steps)).toEqual(["done", "current", "upcoming", "upcoming"]);
    expect(steps[0].detail).toBe("Cat · 4.2 kg");
  });

  it("an unverified caller needs both species and weight", () => {
    expect(states(journeySteps({ ...EMPTY, slots: { species: "dog", weightKg: null } }))[0]).toBe("current");
    const both = journeySteps({ ...EMPTY, slots: { species: "dog", weightKg: 18.14 } });
    expect(states(both)).toEqual(["done", "current", "upcoming", "upcoming"]);
    expect(both[0].detail).toBe("Dog · 18.1 kg");
  });

  it("Biscuit: Rev 1 waits for a re-check; Rev 2 leaves the handoff open while the vet is ringing", () => {
    const rev1 = journeySteps(input(CASES.biscuit.rev1));
    expect(states(rev1)).toEqual(["done", "done", "current", "upcoming"]);
    expect(details(rev1)).toEqual(["Dog · 18 kg", "57 mg/kg", "Listening", "Sheet ready"]);
    const rev2 = journeySteps(input(CASES.biscuit.rev2));
    expect(states(rev2)).toEqual(["done", "done", "done", "current"]);
    expect(details(rev2)).toEqual(["Dog · 18 kg", "86.7 mg/kg", "Rev 2", "Bridging"]);
  });

  it("Mochi: any exposure, the transfer owed after Rev 1 and made after the barge-in", () => {
    const rev1 = journeySteps(input(CASES.mochi.rev1));
    expect(states(rev1)).toEqual(["done", "done", "current", "upcoming"]);
    expect(details(rev1)).toEqual(["Cat · 4.2 kg", "Any exposure", "Listening", "Vet next"]);
    const rev2 = journeySteps(input(CASES.mochi.rev2));
    expect(states(rev2)).toEqual(["done", "done", "done", "current"]);
    expect(details(rev2)).toEqual(["Cat · 4.2 kg", "Any exposure", "Rev 2", "Bridging"]);
  });

  it("only ever moves forward through each replay", () => {
    for (const name of ["biscuit", "mochi"] as const) {
      const { rev1, rev2 } = CASES[name];
      const accepted = { ...input(rev2), handoff: { ...rev2.handoff!, status: "vet_accepted" } };
      const completed = { ...input(rev2), handoff: { ...rev2.handoff!, status: "completed" } };
      const counts = [EMPTY, { ...EMPTY, pet: rev1.pet }, input(rev1), input(rev2), accepted, completed].map((i) => done(journeySteps(i)));
      expect(counts, name).toEqual([0, 1, 2, 3, 3, 4]);
    }
  });

  it("marks steps that won't happen as not needed", () => {
    // Transferred at Rev 1 (e.g. vase water in the first report): there was no re-check.
    const direct = journeySteps({ ...input(CASES.mochi.rev1), handoff: { status: "completed" } as Handoff });
    expect(states(direct)).toEqual(["done", "done", "skipped", "done"]);
    expect(direct[2].detail).toBe("");
    // Home care: no ER sheet step.
    const c = { ...CASES.biscuit.rev1.case!, tier: "SAFE_MONITOR" } as CaseData;
    const home = journeySteps({ ...input(CASES.biscuit.rev1), caseData: c });
    expect(states(home)[3]).toBe("skipped");
    expect(home[3].detail).toBe("No ER visit");
  });

  it("an urgent Rev 2 with no warm transfer leaves the sheet as the current step", () => {
    const c = { ...CASES.biscuit.rev2.case!, tier: "URGENT_ER" } as CaseData;
    const steps = journeySteps({ ...input(CASES.biscuit.rev2), caseData: c, handoff: null });
    expect(states(steps)).toEqual(["done", "done", "done", "current"]);
    expect(steps[3].detail).toBe("Sheet ready");
  });

  it("a case opened without a weight still completes intake", () => {
    const c = { ...CASES.mochi.rev1.case!, weightKg: null, weightLb: null };
    const a = { ...CASES.mochi.rev1.assessment!, weightKg: null, weightLb: null } as Assessment;
    const steps = journeySteps({ pet: null, assessment: a, caseData: c, handoff: null });
    expect(states(steps).slice(0, 2)).toEqual(["done", "done"]);
    expect(steps[0].detail).toBe("Cat");
  });
});

describe("handoff is checked off only once the bridge is confirmed", () => {
  const rev2 = input(CASES.biscuit.rev2);
  const at = (status: string) => journeySteps({ ...rev2, handoff: { ...rev2.handoff!, status } })[3];

  it.each(["bridging", "whispering"])("%s stays unchecked", (status) => {
    expect([at(status).state, at(status).detail]).toEqual(["current", "Bridging"]);
  });

  it("vet_accepted stays unchecked until bridge confirmation", () => {
    expect([at("vet_accepted").state, at("vet_accepted").detail]).toEqual(["current", "Vet accepted"]);
  });

  it.each([
    ["connected", "Connected"],
    ["completed", "Completed"],
  ])("%s checks it off", (status, detail) => {
    expect([at(status).state, at(status).detail]).toEqual(["done", detail]);
  });

  it.each(["vet_declined", "no_answer", "busy", "failed", "canceled"])("%s is never checked off", (status) => {
    expect([at(status).state, at(status).detail]).toEqual(["failed", "Not connected"]);
  });

  it("renders the bar without a check mark until bridge confirmation", () => {
    const bar = (status: string) =>
      renderToStaticMarkup(createElement(JourneyBar, { steps: journeySteps({ ...rev2, handoff: { ...rev2.handoff!, status } }) }));
    const handoffStep = (out: string) => out.slice(out.indexOf('data-step="handoff"'));
    expect(handoffStep(bar("bridging"))).not.toContain("<svg");
    expect(handoffStep(bar("bridging"))).toContain(", current");
    expect(handoffStep(bar("vet_accepted"))).not.toContain("<svg");
    expect(handoffStep(bar("vet_accepted"))).toContain(", current");
    expect(handoffStep(bar("completed"))).toContain("<svg");
    expect(handoffStep(bar("completed"))).toContain(", complete");
    expect(handoffStep(bar("no_answer"))).toContain(", not connected");
  });

  it("a red flag with no dose skips evaluation and waits on the vet", () => {
    const steps = journeySteps({
      ...EMPTY,
      redFlag: { signs: ["seizure"], species: "dog", weightKg: null, toxin: null, toxinName: null, petName: null, at: 0 },
      handoff: { status: "bridging" } as Handoff,
    });
    expect(states(steps)).toEqual(["done", "skipped", "skipped", "current"]);
    expect(details(steps)).toEqual(["Dog", "Red flag", "", "Bridging"]);
  });
});

describe("journey bar width", () => {
  it("keeps every detail short enough for the 1280px bar", () => {
    const heavy = { ...CASES.biscuit.rev1.assessment!, doseMgKg: 1114.3 } as Assessment;
    const c = { ...CASES.biscuit.rev1.case!, weightKg: 39.92 };
    for (const steps of [
      journeySteps({ ...input(CASES.biscuit.rev1), assessment: heavy, caseData: c }),
      journeySteps(input(CASES.mochi.rev1)),
      journeySteps(input(CASES.mochi.rev2)),
    ]) {
      for (const s of steps) expect(s.detail.length).toBeLessThanOrEqual(14);
    }
  });
});

describe("journey bar", () => {
  const html = (steps: JourneyStep[], onOpenSheet?: () => void) => renderToStaticMarkup(createElement(JourneyBar, { steps, onOpenSheet }));

  it("marks the current step and opens the sheet from step 4 only once there is one", () => {
    const rev1 = journeySteps(input(CASES.biscuit.rev1));
    const closed = html(rev1);
    expect(closed).toContain('aria-label="Clinical triage journey"');
    expect(closed.match(/aria-current="step"/g)).toHaveLength(1);
    expect(closed).toMatch(/data-step="recheck" aria-current="step"/);
    expect(closed).not.toContain("<button");
    const open = html(rev1, () => undefined);
    expect(open.match(/<button/g)).toHaveLength(1);
    expect(open).toContain("Open the 1-page ER intake sheet");
  });

  it("says each step's state for screen readers", () => {
    const out = html(journeySteps(input(CASES.mochi.rev1)));
    for (const s of [", complete", ", current", ", upcoming"]) expect(out).toContain(s);
  });
});

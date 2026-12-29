import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { afterEach, describe, expect, it, vi } from "vitest";
import { PrintSheet, SbarActions, SbarSheet, copyText } from "../components/SbarCard";
import { SmsHandoff } from "../components/SmsHandoff";
import { DEFAULT_BANDS } from "./meter";
import {
  NO_EMESIS_FLAG, SBAR_FOOTER, THRESHOLD_SOURCE, buildSbar, citation, etaMinutes, formatSbarText, revisionDelta, thresholdLine,
  type SbarBrief, type SbarInput,
} from "./sbar";
import type { Assessment, CaseData, Clinic, Handoff, Pet, Revision } from "./types";

// Fixtures mirror what the server returns for the `?demo=1` replay (Rev 1, then the barge-in Rev 2).

const PET: Pet = {
  name: "Biscuit", species: "dog", breed: "Golden Retriever", sex: "male", weightLb: 39.7, weightKg: 18, age: "11 months",
  owner: "Maya Chen", allergies: "Sulfa drugs", chronic: null, clinic: "Northgate Family Vet",
};

const CLINIC: Clinic = {
  id: "lakeunion", name: "Lake Union 24/7 Pet ER", address: "1420 Fairview Ave N", phone: "+1 206 555 0141", distance_mi: 3.1,
  wait_min: 8, oxygen: true, dialysis: false, map_x: 0.68, map_y: 0.3, bay_prefix: "LKU", recommended: true,
};

const SHAKING = "Pet is shaking, seizing, weak or not fully alert: high aspiration risk.";

const REV1_ASSESSMENT: Assessment = {
  toxin: "dark_chocolate", toxinName: "70% dark chocolate", compound: "theobromine", species: "dog", weightKg: 18, weightLb: 39.7,
  amount: 3, unit: "bar", mgPerUnit: 342, totalMg: 1026, doseMgKg: 57, formula: "3 bars × 342 mg = 1026 mg ÷ 18.00 kg",
  anyExposure: false, band: "CARDIAC", expectedSigns: "racing heart, arrhythmia, hyperactivity", tier: "URGENT_ER", symptoms: [],
  nextThresholdMgKg: 60, bands: DEFAULT_BANDS, scaleMax: 90, minutesSinceIngestion: 15,
  emesis: { homeInduction: false, instruction: "", vetMayConsider: true, contraindications: [], windowMinutes: 120, windowRemainingMin: 105 },
  doNot: [], revision: 1, note: "~228 mg theobromine per oz; a standard snack bar is 1.5 oz (42 g).",
};

const REV2_ASSESSMENT: Assessment = {
  ...REV1_ASSESSMENT, toxin: "baking_chocolate", toxinName: "unsweetened baking chocolate", amount: 4, unit: "square", mgPerUnit: 390,
  totalMg: 1560, doseMgKg: 86.7, formula: "4 squares × 390 mg = 1560 mg ÷ 18.00 kg", band: "SEIZURE / CRITICAL",
  expectedSigns: "tremors, seizures, collapse", tier: "CRITICAL_ER", symptoms: ["tremors"], nextThresholdMgKg: null,
  emesis: { ...REV1_ASSESSMENT.emesis, vetMayConsider: false, contraindications: [SHAKING] },
  revision: 2, note: "~390 mg theobromine per oz; one baking square is 1 oz.",
};

const REV1_CASE: CaseData = {
  caseId: "PAW-4091", revision: 1, tier: "URGENT_ER", band: "CARDIAC", doseMgKg: 57, totalMg: 1026, toxin: "dark_chocolate",
  toxinName: "70% dark chocolate", compound: "theobromine", amount: "3 bars", species: "dog", petName: "Biscuit",
  breed: "Golden Retriever", owner: "Maya Chen", allergies: "Sulfa drugs", chronic: null, weightKg: 18, weightLb: 39.7,
  minutesSinceIngestion: 15, symptoms: "none reported", erClinicId: "lakeunion", erClinicName: "Lake Union 24/7 Pet ER",
  erClinicAddress: "1420 Fairview Ave N", erBayCode: "LKU-B6", erBayPriority: "P2", status: "HOLDING_BAY", language: "en-US",
  verified: true,
};

const REV2_CASE: CaseData = {
  ...REV1_CASE, revision: 2, tier: "CRITICAL_ER", band: "SEIZURE / CRITICAL", doseMgKg: 86.7, totalMg: 1560, toxin: "baking_chocolate",
  toxinName: "unsweetened baking chocolate", amount: "4 squares", symptoms: "tremors", erBayCode: "LKU-R1", erBayPriority: "P1",
  status: "HANDOFF",
};

const BARGE_IN_REASON =
  "Caller correction (barge-in): substance 70% dark chocolate → unsweetened baking chocolate; amount 3 bars → 4 squares; new signs: tremors";

const REVISIONS: Revision[] = [
  { revision: 1, data: REV1_CASE, diff: [], reason: "Initial triage", at: 1 },
  { revision: 2, data: REV2_CASE, diff: [{ field: "doseMgKg", before: 57, after: 86.7 }], reason: BARGE_IN_REASON, at: 2 },
];

const HANDOFF: Handoff = {
  reason: "CRITICAL_ER 86.7 mg/kg; signs: tremors", caseId: "PAW-4091", revision: 2, vetLine: "simulated on-call DVM",
  whisper: "Pawline E R briefing.", handoffData: {}, connectAction: "/twiml/handoff", status: "bridging", at: 3,
};

const SINGLE: SbarInput = { caseData: REV1_CASE, assessment: REV1_ASSESSMENT, pet: PET, revisions: [REVISIONS[0]], clinic: CLINIC, handoff: null };
const ESCALATED: SbarInput = { caseData: REV2_CASE, assessment: REV2_ASSESSMENT, pet: PET, revisions: REVISIONS, clinic: CLINIC, handoff: HANDOFF };

const lines = (b: SbarBrief, key: "S" | "B" | "A" | "R") => b.sections.find((s) => s.key === key)!.lines;
const notes = (b: SbarBrief) => b.sections.find((s) => s.key === "A")!.notes!;
const html = (el: Parameters<typeof renderToStaticMarkup>[0]) => renderToStaticMarkup(el);

afterEach(() => vi.unstubAllGlobals());

describe("SBAR · single-toxin case (Rev 1)", () => {
  const brief = buildSbar(SINGLE)!;

  it("has the four SBAR sections in order", () => {
    expect(brief.title).toBe("Vet ER handoff");
    expect(brief.caseLine).toBe("PAW-4091 Rev 1 · Urgent ER (P2)");
    expect(brief.sections.map((s) => `${s.key} ${s.label}`)).toEqual(["S Situation", "B Background", "A Assessment", "R Recommendation"]);
    expect(brief.footer).toBe(SBAR_FOOTER);
  });

  it("states the patient, the exposure and the record", () => {
    expect(lines(brief, "S")).toEqual([
      "Biscuit · dog · Golden Retriever · 18.0 kg (39.7 lb)",
      "3 bars of 70% dark chocolate ingested ~15 min ago · signs: none reported",
    ]);
    expect(lines(brief, "B")).toEqual(["Owner on file (name withheld) · verified clinic record (PIN) · 11 months", "Allergies: Sulfa drugs · chronic: none on file"]);
  });

  it("shows the engine's own dose arithmetic with the band and threshold source", () => {
    expect(lines(brief, "A")).toEqual([
      "Dose: 3 bars × 342 mg = 1026 mg ÷ 18.00 kg = 57.0 mg/kg theobromine",
      "Band: Cardiac · expect racing heart, arrhythmia, hyperactivity",
      "Rev 1 on file · no amendments",
    ]);
    expect(notes(brief)).toEqual([
      "Theobromine thresholds (dog): mild GI ≥20 · cardiac ≥40 · seizure / critical ≥60 mg/kg",
      "~228 mg theobromine per oz; a standard snack bar is 1.5 oz (42 g). Thresholds: Merck Veterinary Manual, chocolate toxicosis.",
    ]);
  });

  it("routes to the held bay with a labelled drive estimate", () => {
    expect(lines(brief, "R")).toEqual([
      "DEMO directory · Lake Union 24/7 Pet ER, 1420 Fairview Ave N · simulated bay LKU-B6 (P2)",
      "ETA ~7 min drive (3.1 mi at 25 mph est.) · intake wait ~8 min",
      "Owner en route; demo bay is simulated, nothing is reserved",
    ]);
    expect(brief.flags).toEqual([NO_EMESIS_FLAG, "Allergy on file: Sulfa drugs. Check before prescribing."]);
  });
});

describe("SBAR · Rev 2 escalation after the barge-in", () => {
  const brief = buildSbar(ESCALATED)!;

  it("leads with the critical tier and the corrected exposure", () => {
    expect(brief.caseLine).toBe("PAW-4091 Rev 2 · Critical ER (P1)");
    expect(brief.tier).toBe("CRITICAL_ER");
    expect(lines(brief, "S")[1]).toBe("4 squares of unsweetened baking chocolate ingested ~15 min ago · signs: tremors");
    expect(lines(brief, "A")[0]).toBe("Dose: 4 squares × 390 mg = 1560 mg ÷ 18.00 kg = 86.7 mg/kg theobromine");
    expect(lines(brief, "A")[1]).toBe("Band: Seizure / critical · expect tremors, seizures, collapse");
  });

  it("spells out what changed since Rev 1", () => {
    expect(lines(brief, "A").slice(2)).toEqual([
      "Rev 1 → Rev 2: 57.0 mg/kg → 86.7 mg/kg (+29.7) · Urgent ER → Critical ER · P2 → P1",
      "Exposure corrected: 3 bars of 70% dark chocolate → 4 squares of unsweetened baking chocolate",
    ]);
    // Same exposure, new signs: the server's reason is the explanation.
    const sameFood = revisionDelta([REVISIONS[0], { ...REVISIONS[1], data: { ...REV2_CASE, toxinName: REV1_CASE.toxinName, amount: "3 bars" } }]);
    expect(sameFood.at(-1)).toBe(`Why: ${BARGE_IN_REASON}`);
  });

  it("describes the warm transfer without repeating the simulated line", () => {
    expect(lines(brief, "R").at(-1)).toBe("Warm transfer to simulated on-call DVM; whisper briefing plays before the owner is bridged");
    const real = buildSbar({ ...ESCALATED, handoff: { ...HANDOFF, vetLine: "•••• 0199" } })!;
    expect(lines(real, "R").at(-1)).toBe("Warm transfer to on-call DVM (•••• 0199); whisper briefing plays before the owner is bridged");
  });

  it("flags the contraindications: no home emesis, aspiration risk, allergy", () => {
    expect(brief.flags).toEqual([NO_EMESIS_FLAG, SHAKING, "Allergy on file: Sulfa drugs. Check before prescribing."]);
    expect(new Set(brief.flags).size).toBe(brief.flags.length);
  });
});

describe("SBAR · safety flags and edge cases", () => {
  const PEROXIDE = "Hydrogen peroxide is unsafe for cats; never give it at home.";
  const LATE = "More than 120 minutes since ingestion: inducing vomiting is unlikely to help.";

  it("unverified cat with a lily: dose-independent, every contraindication, weight to re-check", () => {
    const lily: Assessment = {
      ...REV1_ASSESSMENT, toxin: "lilies", toxinName: "true lily (Lilium/Hemerocallis)", compound: "lily nephrotoxin", species: "cat",
      weightKg: 4.31, weightLb: 9.5, anyExposure: true, band: "EMERGENCY · KIDNEY INJURY", expectedSigns: "acute kidney injury within 24-72 h",
      tier: "CRITICAL_ER", bands: [{ label: "EMERGENCY · KIDNEY INJURY", start: 0, tier: "CRITICAL_ER" }], minutesSinceIngestion: 150,
      emesis: { ...REV1_ASSESSMENT.emesis, vetMayConsider: false, contraindications: [LATE, PEROXIDE] }, note: "Any part is an emergency for cats.",
    };
    const c: CaseData = {
      ...REV1_CASE, tier: "CRITICAL_ER", species: "cat", petName: null, breed: null, owner: null, allergies: null, weightKg: 4.31,
      weightLb: 9.5, toxin: "lilies", toxinName: lily.toxinName, amount: "1 leaf", erBayCode: "LKU-R1", erBayPriority: "P1", verified: false,
    };
    const b = buildSbar({ caseData: c, assessment: lily, pet: null, revisions: [], clinic: null, handoff: null })!;
    expect(lines(b, "S")[0]).toBe("Unverified cat · 4.3 kg (9.5 lb)");
    expect(lines(b, "B")).toEqual(["Owner not on file · unverified caller", "Allergies and chronic conditions: unknown (no clinic record)"]);
    expect(lines(b, "A")[0]).toBe("Dose: any exposure (dose-independent)");
    expect(notes(b)).toEqual([
      "Lily nephrotoxin (cat): dose-independent, any exposure counts",
      "Any part is an emergency for cats. Source: published veterinary toxicology reference values.",
    ]);
    expect(lines(b, "R")).toEqual([
      "DEMO directory · Lake Union 24/7 Pet ER, 1420 Fairview Ave N · simulated bay LKU-R1 (P1)",
      "Owner en route; demo bay is simulated, nothing is reserved",
    ]);
    expect(b.flags).toEqual([NO_EMESIS_FLAG, LATE, PEROXIDE, "Unverified caller: weight is owner-reported; re-weigh on intake."]);
  });

  it("home-care tiers never claim the owner is on the way", () => {
    const at = (tier: CaseData["tier"]) => lines(buildSbar({ ...SINGLE, caseData: { ...REV1_CASE, tier } })!, "R").at(-1);
    expect(at("VET_CALLBACK")).toBe("Owner advised to call regular vet today or ASPCA Poison Control (888-426-4435)");
    expect(at("SAFE_MONITOR")).toBe("Monitor at home; vet callback if signs appear");
  });

  it("only credits Merck with the cut-offs that match it", () => {
    expect(THRESHOLD_SOURCE.theobromine).toBe("Thresholds: Merck Veterinary Manual, chocolate toxicosis.");
    expect(THRESHOLD_SOURCE.xylitol).toMatch(/^Thresholds: Merck Veterinary Manual, xylitol toxicosis/);
    for (const compound of ["ibuprofen", "acetaminophen"]) {
      expect(citation({ ...REV1_ASSESSMENT, compound, note: undefined })).toMatch(/^Conservative triage cut-offs; Merck/);
    }
    expect(citation({ ...REV1_ASSESSMENT, compound: "tartaric acid (suspected)", note: undefined })).not.toContain("Merck");
    expect(citation({ ...REV1_ASSESSMENT, compound: "xylitol", species: "cat" })).toContain("in dogs only");
    expect(citation({ ...REV1_ASSESSMENT, compound: "xylitol", species: "dog" })).not.toContain("in dogs only");
  });

  it("keeps 'any dose' visible when the lowest band is already an ER visit", () => {
    const cat: Assessment = {
      ...REV1_ASSESSMENT, compound: "acetaminophen", species: "cat",
      bands: [{ label: "ANY DOSE", start: 0, tier: "URGENT_ER" }, { label: "METHEMOGLOBINEMIA", start: 10, tier: "CRITICAL_ER" }],
    };
    expect(thresholdLine(cat)).toBe("Acetaminophen thresholds (cat): any dose urgent ER · methemoglobinemia ≥10 mg/kg");
    const dog: Assessment = {
      ...REV1_ASSESSMENT, compound: "acetaminophen",
      bands: [{ label: "SUB-THRESHOLD", start: 0, tier: "VET_CALLBACK" }, { label: "HEPATIC / MetHb", start: 75, tier: "CRITICAL_ER" }],
    };
    expect(thresholdLine(dog)).toBe("Acetaminophen thresholds (dog): hepatic / MetHb ≥75 mg/kg");
  });

  it("drops the meaningless mg/kg delta for dose-independent toxins", () => {
    expect(revisionDelta(REVISIONS, true)[0]).toBe("Rev 1 → Rev 2: Urgent ER → Critical ER · P2 → P1");
  });

  it("needs a case and an assessment, and estimates ETA defensively", () => {
    expect(buildSbar({ ...SINGLE, caseData: null })).toBeNull();
    expect(buildSbar({ ...SINGLE, assessment: null })).toBeNull();
    expect(etaMinutes(3.1)).toBe(7);
    expect(etaMinutes(10, 30)).toBe(20);
    expect(etaMinutes(0)).toBe(1);
    expect(etaMinutes(Number.NaN)).toBe(1);
  });
});

describe("SBAR · clipboard, card and print sheet", () => {
  const brief = buildSbar(ESCALATED)!;

  it("formats a plain-text brief that pastes into an EMR note", () => {
    const out = formatSbarText(brief).split("\n");
    expect(out[0]).toBe("Pawline Vet ER handoff (SBAR) · PAW-4091 Rev 2 · Critical ER (P1)");
    expect(out.indexOf("Safety flags")).toBeLessThan(out.indexOf("S · Situation"));
    expect(out).toContain("  Theobromine thresholds (dog): mild GI ≥20 · cardiac ≥40 · seizure / critical ≥60 mg/kg");
    for (const header of ["S · Situation", "B · Background", "A · Assessment", "R · Recommendation", "Safety flags"]) expect(out).toContain(header);
    expect(out).toContain(`  ! ${NO_EMESIS_FLAG}`);
    expect(out.at(-1)).toBe(SBAR_FOOTER);
    expect(out.join("\n")).not.toMatch(/undefined|null|NaN/);
  });

  it("copies with the Clipboard API, falling back to a textarea on plain http", async () => {
    const writeText = vi.fn(async () => undefined);
    vi.stubGlobal("navigator", { clipboard: { writeText } });
    expect(await copyText("brief")).toBe(true);
    expect(writeText).toHaveBeenCalledWith("brief");

    const area = { value: "", style: {}, setAttribute: () => undefined, select: () => undefined, remove: vi.fn() };
    const execCommand = vi.fn(() => true);
    vi.stubGlobal("navigator", {});
    vi.stubGlobal("document", { createElement: () => area, body: { appendChild: () => undefined }, execCommand });
    expect(await copyText("brief")).toBe(true);
    expect(area.value).toBe("brief");
    expect(execCommand).toHaveBeenCalledWith("copy");
    expect(area.remove).toHaveBeenCalled();
  });

  it("renders the on-screen card and the print-only sheet from the same brief", () => {
    const card = html(createElement(SbarSheet, { brief }));
    const sheet = html(createElement(PrintSheet, { brief, printedAt: new Date("2027-01-02T23:30:00") }));
    for (const out of [card, sheet]) {
      expect(out).toContain("Warm transfer to simulated on-call DVM");
      expect(out).toContain(NO_EMESIS_FLAG);
      expect(out).toContain("aspiration risk");
      expect(out).toContain("Merck Veterinary Manual");
      expect(out.indexOf("aspiration risk")).toBeLessThan(out.indexOf("Situation"));
    }
    expect(sheet).toContain("Vet ER handoff (SBAR)");
    expect(sheet).toContain("Printed Jan 2, 2027");
    expect(html(createElement(PrintSheet, { brief: null }))).toBe("");
  });

  it("enables copy and print only once there is a brief", () => {
    expect(html(createElement(SbarActions, { brief: null, onPrint: () => undefined })).match(/disabled=""/g)).toHaveLength(2);
    const ready = html(createElement(SbarActions, { brief, onPrint: () => undefined }));
    expect(ready).toContain("Copy SBAR Brief");
    expect(ready).toContain("Print Vet Handoff");
    expect(ready).not.toContain("disabled");
  });

  it("sits in the SMS & vet handoff tab, with a placeholder before the dose is known", () => {
    const filled = html(createElement(SmsHandoff, { sms: [], handoff: HANDOFF, sbar: brief }));
    expect(filled).toContain("PAW-4091 Rev 2 · Critical ER (P1)");
    expect(filled).toContain("On-call ER vet briefing");
    expect(html(createElement(SmsHandoff, { sms: [], handoff: null }))).toContain("the SBAR brief for the ER vet appears here");
  });
});

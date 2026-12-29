import { readFileSync } from "node:fs";
import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { afterEach, describe, expect, it, vi } from "vitest";
import App from "../App";
import { CaseCard } from "../components/CaseCard";
import { CaseSwitcher } from "../components/CaseSwitcher";
import { ClinicalHero, emesisCallout, heroSummary } from "../components/ClinicalHero";
import { IntakeSheet, MIN_FIT, SheetPreview, fitToPage, sheetStamp, shownTrail, trailTime } from "../components/IntakeSheet";
import { PatientCard } from "../components/PatientCard";
import { PrintSheet } from "../components/SbarCard";
import { SmsHandoff } from "../components/SmsHandoff";
import { ACUITY_CODE, NO_EMESIS_FLAG, buildSbar, formatSbarText, revisionTrail, weightText, type SbarBrief } from "./sbar";
import fixture from "./replay.fixture.json";
import type { Snapshot, Tier } from "./types";

// `replay.fixture.json` is the engine's own output (tests/test_pawline.py keeps it current).
type State = Pick<Snapshot, "pet" | "assessment" | "case" | "revisions" | "recommendedClinic" | "handoff">;
const CASES = fixture as unknown as Record<"biscuit" | "mochi", Record<"rev1" | "rev2", State>>;

const brief = (s: State): SbarBrief =>
  buildSbar({ caseData: s.case, assessment: s.assessment, pet: s.pet, revisions: s.revisions, clinic: s.recommendedClinic, handoff: s.handoff })!;
const html = (el: Parameters<typeof renderToStaticMarkup>[0]) => renderToStaticMarkup(el);
const text = (markup: string) => markup.replace(/<[^>]+>/g, "\n").replace(/&#x27;/g, "'").replace(/&amp;/g, "&");
const sheet = (s: State) => html(createElement(IntakeSheet, { brief: brief(s), preparedAt: new Date("2027-01-02T23:30:00") }));
const lines = (b: SbarBrief, key: "S" | "B" | "A" | "R") => b.sections.find((x) => x.key === key)!.lines;

/** Every sentence that mentions vomiting must forbid it, name a sign to expect, or be the vet's own procedure. */
function homeEmesisAdvice(body: string): string[] {
  return body
    .split(/(?<=[.!?])\s+|\n|;\s/)
    .filter((s) => /vomit|emesis/i.test(s))
    .filter((s) => !/\b(never|no|not|don't|do not)\b|vet-induced|expect|drooling/i.test(s));
}

afterEach(() => vi.unstubAllGlobals());

describe("acuity banner", () => {
  it("is RED for critical, AMBER for urgent or callback, GREEN for monitoring", () => {
    const codes = (["CRITICAL_ER", "URGENT_ER", "VET_CALLBACK", "SAFE_MONITOR"] as Tier[]).map((t) => ACUITY_CODE[t]);
    expect(codes).toEqual(["RED", "AMBER", "AMBER", "GREEN"]);
    expect(brief(CASES.biscuit.rev1).acuity).toEqual({
      code: "AMBER", label: "Urgent ER", priority: "P2", reason: "57.0 mg/kg theobromine, cardiac band",
    });
    expect(brief(CASES.biscuit.rev2).acuity).toEqual({
      code: "RED", label: "Critical ER", priority: "P1", reason: "86.7 mg/kg theobromine, seizure / critical band · tremors",
    });
    expect(brief(CASES.mochi.rev1).acuity).toEqual({
      code: "RED", label: "Critical ER", priority: "P1", reason: "True-lily exposure in a cat: acute kidney injury risk",
    });
  });
});

describe("intake sheet · Biscuit (dog, chocolate)", () => {
  const b = brief(CASES.biscuit.rev2);

  it("shows species, weight and the exact toxin math with its Merck citation", () => {
    expect(b.patient).toEqual({ name: "Biscuit", signalment: "Dog · Golden Retriever · Male · 11 months", weight: "18.0 kg (39.7 lb)" });
    expect(b.toxin.heading).toBe("Exact toxin math");
    expect(b.toxin.headline).toBe("4 squares × 390 mg = 1560 mg ÷ 18.00 kg = 86.7 mg/kg theobromine");
    expect(b.toxin.lines[0]).toBe("Theobromine thresholds (dog): mild GI ≥20 · cardiac ≥40 · seizure / critical ≥60 mg/kg");
    expect(b.toxin.citations[0]).toContain("Merck Veterinary Manual, chocolate toxicosis");
    expect(b.plan).toEqual([]);
  });

  it("keeps the Rev 1 → Rev 2 trail", () => {
    expect(b.trail.map((r) => [r.revision, r.exposure, r.triage, r.bay, r.change])).toEqual([
      [1, "3 bars · 70% dark", "57.0 mg/kg · Urgent ER · P2", CASES.biscuit.rev1.case!.erBayCode, "First report"],
      [2, "4 squares · baking chocolate", "86.7 mg/kg · Critical ER · P1", "LKU-R1", "Updated: substance, new signs"],
    ]);
    expect(revisionTrail([])).toEqual([]);
  });

  it("gives the incoming ER ETA and the owner checklist", () => {
    expect(b.arrival.eta).toBe("ETA ~7 min");
    expect(b.arrival.detail).toBe("Demo · 3.1 mi at 25 mph est. · intake wait ~8 min");
    expect(b.arrival.destination).toBe("DEMO directory · Lake Union 24/7 Pet ER, 1420 Fairview Ave N · simulated bay LKU-R1 (P1)");
    expect(b.checklist.do).toContain("Bring the wrapper or packaging.");
    expect(b.checklist.dont).toContain("Do not induce vomiting unless a vet tells you to.");
    expect(homeEmesisAdvice([...b.checklist.do, ...b.flags].join("\n"))).toEqual([]);
  });
});

describe("intake sheet · Mochi (cat, Easter lily)", () => {
  const first = brief(CASES.mochi.rev1);
  const second = brief(CASES.mochi.rev2);

  it("replaces dose math with the feline lily contraindication, cited to Merck and the FDA", () => {
    for (const b of [first, second]) {
      expect(b.patient.weight).toBe("4.2 kg (9.3 lb)");
      expect(b.toxin.heading).toBe("Feline lily contraindication");
      expect(b.toxin.headline).toContain("No safe dose");
      expect(b.toxin.citations[0]).toMatch(/^Merck Veterinary Manual/);
      expect(b.toxin.citations[1]).toMatch(/^U\.S\. FDA.*pollen, vase water/);
      expect(b.flags[0]).toBe(NO_EMESIS_FLAG);
      expect(b.flags.join(" ")).toContain("Hydrogen peroxide is unsafe for cats");
    }
    expect(first.toxin.lines[0]).toBe("Exposure: 1 petal · first contact ~5 min ago");
    expect(second.toxin.lines[0]).toBe("Exposure: 1 petal + vase water · first contact ~30 min ago");
  });

  it("sets out decontamination and the 48-72 h IV fluid protocol", () => {
    const plan = second.plan.join(" ");
    expect(plan).toContain("activated charcoal with cathartic");
    expect(plan).toContain("IV fluid diuresis at 2–3× maintenance for 48–72 hours");
    expect(lines(second, "R").slice(0, second.plan.length)).toEqual(second.plan);
  });

  it("shows the vase-water revision, the dialysis-capable ER and its ETA", () => {
    expect(first.trail).toHaveLength(1);
    expect(second.trail[1]).toMatchObject({ revision: 2, exposure: "1 petal + vase water · true lily", change: "Updated: exposure, timing" });
    expect(lines(second, "A")).toContain("Rev 1 → Rev 2: still Critical ER (P1)");
    expect(lines(second, "A")).toContain("Exposure updated: 1 petal → 1 petal + vase water");
    expect(second.arrival.eta).toBe("ETA ~20 min");
    expect(second.arrival.destination).toContain("Metro Veterinary Specialists");
    expect(second.arrival.destination).toContain("bay MVS-R1 (P1)");
    expect(second.arrival.transfer).toContain("Warm transfer");
    expect(first.arrival.transfer).not.toContain("Warm transfer"); // still owed at Rev 1
  });

  it("never invents a dose and never tells the owner to induce vomiting", () => {
    for (const s of [CASES.mochi.rev1, CASES.mochi.rev2]) {
      const everything = `${formatSbarText(brief(s))}\n${text(sheet(s))}`;
      expect(everything).not.toMatch(/mg\/kg|milligram|\bundefined\b|\bnull\b|\bNaN\b/);
      expect(homeEmesisAdvice(everything)).toEqual([]);
    }
    expect(second.checklist.dont[0]).toBe("Don't make your cat vomit: no peroxide or salt.");
  });

  it("puts the protocol in the clipboard brief too", () => {
    const out = formatSbarText(second);
    expect(out).toContain("48–72 hours");
    expect(out).toContain("Exposure updated: 1 petal → 1 petal + vase water");
  });
});

describe("intake sheet · document", () => {
  it("reads top to bottom: acuity, patient, flags, S-B-A-R, trail, checklist", () => {
    for (const s of [CASES.biscuit.rev2, CASES.mochi.rev2]) {
      const out = sheet(s);
      const order = [
        "Veterinary ER intake sheet", "ip-acuity", "ip-patient", "ip-flags", "Situation", "Background", "Assessment",
        "Recommendation", "Revision trail", "Owner safety checklist", "Received by",
      ].map((k) => out.indexOf(k));
      expect(order.every((at, i) => at > (order[i - 1] ?? -1))).toBe(true);
      for (const t of ["RED", "Critical ER · P1", "Rev 1", "Rev 2", "ETA ~", "Merck Veterinary Manual", "Do", "Don&#x27;t"]) {
        expect(out).toContain(t);
      }
    }
    expect(sheet(CASES.biscuit.rev1)).toContain("ip-amber");
    expect(sheet(CASES.mochi.rev1)).toContain("ip-red");
  });

  it("prints the same document once, stamped Printed", () => {
    const b = brief(CASES.mochi.rev2);
    const at = new Date("2027-01-02T23:30:00");
    const printed = html(createElement(PrintSheet, { brief: b, printedAt: at }));
    expect(printed.match(/class="print-sheet"/g)).toHaveLength(1);
    expect(printed.match(/class="ip-paper"/g)).toHaveLength(1);
    expect(printed).toContain(`Printed ${sheetStamp(at)}`);
    const preview = html(createElement(IntakeSheet, { brief: b, preparedAt: at }));
    expect(printed.replace('<div class="print-sheet">', "").replace(/<\/div>$/, "").replaceAll("Printed", "Prepared")).toBe(preview);
    expect(html(createElement(PrintSheet, { brief: null }))).toBe("");
  });

  it("previews in a modal dialog with copy, print, Markdown export and close", () => {
    const out = html(createElement(SheetPreview, { brief: brief(CASES.mochi.rev2), onClose: () => undefined, onPrint: () => undefined }));
    expect(out).toContain('role="dialog"');
    expect(out).toContain('aria-modal="true"');
    for (const label of ["Copy SBAR Brief", "Print Intake Sheet", "Export SBAR (.md)", "Close preview"]) expect(out).toContain(label);
  });

  it("opens from the SBAR card", () => {
    const b = brief(CASES.biscuit.rev2);
    expect(html(createElement(SmsHandoff, { sms: [], handoff: null, sbar: b }))).not.toContain("Open 1-page ER sheet");
    expect(html(createElement(SmsHandoff, { sms: [], handoff: null, sbar: b, onOpenSheet: () => undefined }))).toContain("Open 1-page ER sheet");
  });

  it("formats weights and revision times defensively", () => {
    expect(weightText(null, null)).toBe("weight not reported");
    expect(weightText(4.2, 9.3)).toBe("4.2 kg (9.3 lb)");
    expect(trailTime(1)).toBe("");
    expect(trailTime(1_800_000_000)).toMatch(/^\d{1,2}:\d{2}\s[AP]M$/);
  });

  it("shrinks the type only as far as one page needs", () => {
    const page = (natural: number) => {
      let fit = 1;
      return {
        clientHeight: 768,
        get scrollHeight() {
          return Math.max(768, Math.round(natural * fit));
        },
        style: { setProperty: (_: string, v: string) => void (fit = Number(v)) },
      };
    };
    expect(fitToPage(page(700))).toBe(1);
    expect(fitToPage(page(831))).toBe(0.92);
    expect(fitToPage(page(5000))).toBe(MIN_FIT);
  });

  it("condenses a very long revision trail to Rev 1 and the latest two", () => {
    const row = brief(CASES.biscuit.rev2).trail[1];
    const trail = [1, 2, 3, 4, 5, 6].map((revision) => ({ ...row, revision }));
    expect(shownTrail(trail.slice(0, 4))).toHaveLength(4);
    const shown = shownTrail(trail);
    expect(shown.map((r) => ("omitted" in r ? r.omitted : r.revision))).toEqual([1, "Rev 2–4 are in the case record", 5, 6]);
    const out = html(createElement(IntakeSheet, { brief: { ...brief(CASES.biscuit.rev2), trail } }));
    expect(out).toContain("Rev 2–4 are in the case record");
    expect(out.match(/<tr/g)).toHaveLength(5);
  });

  it("is sized as a page and is all that prints", () => {
    const css = readFileSync(new URL("../styles.css", import.meta.url), "utf8");
    const print = css.slice(css.indexOf("@media print"), css.indexOf("@media (prefers-reduced-motion"));
    expect(css).toMatch(/\.ip-paper\s*\{[^}]*aspect-ratio:\s*8\.5 \/ 11/);
    expect(css).toMatch(/\.ip-paper\s*\{[^}]*print-color-adjust:\s*exact/);
    for (const hidden of [".app", ".drawer", ".sheet-overlay"]) expect(print).toContain(`body:has(.print-sheet) ${hidden}`);
    expect(print).toMatch(/\.print-sheet \.ip-paper\s*\{[^}]*break-inside:\s*avoid/);
  });
});

describe("Mochi on the console", () => {
  const { assessment, case: c, pet, revisions } = CASES.mochi.rev2;

  it("reads as an exposure, not a dose", () => {
    const hero = html(createElement(ClinicalHero, { assessment, caseData: c, pet }));
    expect(hero).toContain("Mochi needs the ER now");
    expect(hero).toContain(">Any<");
    expect(hero).not.toContain("mg/kg");
    expect(heroSummary(assessment, c)).toEqual([
      "True lily: 1 petal + vase water", "First contact ~30 min ago", "Simulated bay MVS-R1 (demo) at Metro Veterinary Specialists",
    ]);
    expect(emesisCallout(assessment)).toEqual({ text: "No home emesis · vet decontamination only", crit: true });
  });

  it("the case card shows the exposure that was added and the earlier contact time", () => {
    const card = html(createElement(CaseCard, { caseData: c, pet, assessment, revisions }));
    expect(card).toContain("had a true-lily exposure: 1 petal + vase water.");
    expect(card).toMatch(/Exposure.*1 petal.*1 petal \+ vase water/);
    expect(card).toMatch(/First contact.*~5 min ago.*~30 min ago/);
    expect(card).not.toContain("Amount eaten");
  });

  it("says the vet transfer is next while it is still owed, without claiming a bay", () => {
    const rev1 = CASES.mochi.rev1;
    expect(rev1.case!.status).toBe("HANDOFF_PENDING");
    const card = html(createElement(CaseCard, { caseData: rev1.case, pet: rev1.pet, assessment: rev1.assessment, revisions: rev1.revisions }));
    expect(card).toContain("Rev 1 · vet next");
    expect(card).not.toContain("bay held");
    expect(card).not.toContain("handoff pending");
  });

  it("an unverified cat with no weight renders without one", () => {
    const anon = { ...c!, petName: null, breed: null, owner: null, weightKg: null, weightLb: null };
    expect(html(createElement(PatientCard, { pet: null, caseData: anon }))).toContain("Weight not reported");
    const b = buildSbar({ caseData: { ...anon, verified: false }, assessment, pet: null, revisions: [], clinic: null, handoff: null })!;
    expect(b.patient.weight).toBe("weight not reported");
    expect(b.flags).toContain("Unverified caller: no weight given; weigh on intake.");
    expect(html(createElement(CaseCard, { caseData: anon, pet: null, assessment, revisions: [] }))).toContain("An unverified cat had a true-lily");
  });
});

describe("case switcher", () => {
  it("offers Biscuit (dog) and Mochi (cat) and can be locked during a live call", () => {
    const out = html(createElement(CaseSwitcher, { value: "mochi", onChange: () => undefined }));
    expect(out).toContain('aria-label="Biscuit, dog, chocolate"');
    expect(out).toContain('aria-label="Mochi, cat, Easter lily"');
    expect(out).toMatch(/data-case="mochi" aria-pressed="true"/);
    expect(out).toMatch(/data-case="biscuit" aria-pressed="false"/);
    expect(out).not.toContain("disabled");
    expect(html(createElement(CaseSwitcher, { value: "biscuit", onChange: () => undefined, disabled: true })).match(/disabled=""/g)).toHaveLength(2);
  });

  it("?demo=2 opens the console on Mochi with her walkthrough and OS voice off", () => {
    vi.stubGlobal("window", { location: { search: "?demo=2", protocol: "http:", host: "pawline.test" } });
    vi.stubGlobal("localStorage", { getItem: () => null, setItem: () => undefined });
    const out = html(createElement(App));
    expect(out).toMatch(/data-case="mochi" aria-pressed="true"/);
    expect(out).toContain("Key PIN 6280");
    expect(out).toContain("Cut in: she licked the vase water");
    expect(out).toContain("OS Voice: Off");
    expect(out).toContain("Species &amp; Intake");
  });
});

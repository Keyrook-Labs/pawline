import { readFileSync } from "node:fs";
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";
import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it } from "vitest";
import { AuditLog, summarizeTool } from "./components/AuditLog";
import { CaseCard, LatestExchange, latestExchange } from "./components/CaseCard";
import { ClinicalHero, DoseSpectrum, emesisCallout, heroSummary } from "./components/ClinicalHero";
import { ErBayMap, MAP_H, MAP_PAD, MAP_W, pinLabel, routePath } from "./components/ErBayMap";
import { Inspector, frameSummary } from "./components/Inspector";
import { PatientCard } from "./components/PatientCard";
import { PetPortrait } from "./components/PetPortrait";
import { SmsHandoff } from "./components/SmsHandoff";
import { Transcript } from "./components/Transcript";
import { LED_SEGMENTS, VoiceLine, capsuleBars, ledLevel } from "./components/VoiceLine";
import { CUES, DEMO_CUT_IN, DEMO_PIN } from "./lib/demo";
import { formatDiffValue, latestDiff, parseRevisionDiff, rankDiffRows } from "./lib/diff";
import { DTMF_FREQUENCIES, KEYPAD_LAYOUT, dtmfPair } from "./lib/dtmf";
import { callTimer, consoleProtocols, ingestionClock, kgToLb, langLabel, lbToKg, wsBase } from "./lib/format";
import {
  DEFAULT_BANDS, TIER_LABEL, TIER_PRIORITY, TIER_TONE, bandAt, clinicLabel, clinicMeta, projectBands, projectClinic, scaleMaxFor,
  sentenceCase, spectrumGradient, spectrumStops, tierHeadline, ticksFor, valueToX,
} from "./lib/meter";
import { normalizeSnapshot, parseConsoleMessage } from "./lib/snapshot";
import { DEFAULT_OS_VOICE_MUTED, SIM_CHARS_PER_SECOND, SimSpeaker, spokenPrefix, spokenRatio } from "./lib/speech";
import { EMPTY_PIN } from "./lib/snapshot";
import type { Assessment, CaseData, Clinic, Handoff, Pet, Revision, ToolEntry, TranscriptEntry } from "./lib/types";

const here = dirname(fileURLToPath(import.meta.url));
const css = readFileSync(join(here, "styles.css"), "utf8");
const html = (el: Parameters<typeof renderToStaticMarkup>[0]) => renderToStaticMarkup(el);

const CLINICS: Clinic[] = [
  { id: "cascade", name: "Cascade 24h Vet ER", address: "1420 Alder Way N", phone: "", distance_mi: 3.1, wait_min: 8, oxygen: true, dialysis: false, map_x: 0.68, map_y: 0.3, bay_prefix: "CAS", recommended: true },
  { id: "harborview", name: "Harborview Animal Urgent Care", address: "88 Pier Street", phone: "", distance_mi: 5.4, wait_min: 15, oxygen: true, dialysis: false, map_x: 0.22, map_y: 0.7, bay_prefix: "HAR" },
  { id: "metro", name: "Metro Veterinary Specialists", address: "5100 Meridian Ave", phone: "", distance_mi: 8.2, wait_min: 22, oxygen: true, dialysis: true, map_x: 0.86, map_y: 0.82, bay_prefix: "MVS" },
];

function assessment(over: Partial<Assessment> = {}): Assessment {
  return {
    toxin: "dark_chocolate", toxinName: "70% dark chocolate", compound: "theobromine", species: "dog",
    weightKg: 9.98, weightLb: 22, amount: 2, unit: "bar", mgPerUnit: 342, totalMg: 684, doseMgKg: 68.5,
    formula: "2 bars × 342 mg = 684 mg ÷ 9.98 kg", anyExposure: false, band: "SEIZURE / CRITICAL",
    expectedSigns: "tremors, seizures, collapse", tier: "CRITICAL_ER", symptoms: ["tremors"], nextThresholdMgKg: null,
    bands: DEFAULT_BANDS, scaleMax: 90, minutesSinceIngestion: 16,
    emesis: { homeInduction: false, instruction: "", vetMayConsider: false, contraindications: ["Pet is shaking"], windowMinutes: 120, windowRemainingMin: 104 },
    doNot: [], revision: 2, ...over,
  };
}

const CASE: CaseData = {
  caseId: "PAW-4091", revision: 2, tier: "CRITICAL_ER", band: "SEIZURE / CRITICAL", doseMgKg: 68.5, totalMg: 684,
  toxin: "dark_chocolate", toxinName: "70% dark chocolate", compound: "theobromine", amount: "2 bars", species: "dog",
  petName: "Biscuit", breed: "Golden Retriever", owner: "Maya Chen", allergies: "Sulfa drugs", chronic: null,
  weightKg: 9.98, weightLb: 22, minutesSinceIngestion: 15, symptoms: "tremors", erClinicId: "cascade",
  erClinicName: "Cascade 24h Vet ER", erClinicAddress: "1420 Alder Way N", erBayCode: "CAS-R1", erBayPriority: "P1",
  status: "HANDOFF", language: "en-US", verified: true,
};

const PET: Pet = {
  name: "Biscuit", species: "dog", breed: "Golden Retriever", sex: "male", weightLb: 22, weightKg: 9.98, age: "11 months",
  owner: "Maya Chen", allergies: "Sulfa drugs", chronic: null, clinic: "Northgate Family Vet",
};

const HANDOFF: Handoff = {
  reason: "tremors", caseId: "PAW-4091", revision: 2, vetLine: "simulated on-call DVM", whisper: "Pawline E R briefing. Case PAW 4091.",
  handoffData: {}, connectAction: "/twiml/handoff", status: "bridging", at: 0,
};

const TRANSCRIPT: TranscriptEntry[] = [
  { id: 1, role: "agent", text: "Pawline pet emergency line.", lang: "en-US", at: 1 },
  { id: 2, role: "caller", kind: "dtmf", text: "3104", lang: "en-US", at: 2 },
  { id: 3, role: "caller", text: "Biscuit ate half a bar of 70% dark chocolate.", lang: "en-US", at: 3 },
  {
    id: 4, role: "agent", text: "Okay. Half a bar is about 171 milligrams of theobromine, which is mild.", lang: "en-US",
    spoken: "Okay. Half a bar is", rolledBack: "about 171 milligrams of theobromine, which is mild.", interruptedAtMs: 2100, at: 4,
  },
  { id: 5, role: "caller", text: "Wait, he actually ate TWO bars and he's shaking!", lang: "en-US", at: 5 },
];

const IDLE_PROGRESS = { text: "", spokenChars: 0, ratio: 0, speaking: false };
const noop = () => undefined;

const REVISIONS: Revision[] = [
  { revision: 1, data: { ...CASE, revision: 1 }, diff: [], reason: "Initial triage", at: 1 },
  {
    revision: 2, data: CASE, reason: "Caller correction (barge-in): amount 0.5 bar → 2 bars", at: 2,
    diff: [
      { field: "doseMgKg", before: 17.1, after: 68.5 },
      { field: "tier", before: "SAFE_MONITOR", after: "CRITICAL_ER" },
      { field: "erBayPriority", before: "P4", after: "P1" },
      { field: "erBayCode", before: "CAS-B3", after: "CAS-R1" },
    ],
  },
];

// ------------------------------------------------------------------ DTMF

describe("DTMF", () => {
  it("maps every key to its ITU row/column pair", () => {
    expect(DTMF_FREQUENCIES["1"]).toEqual([697, 1209]);
    expect(DTMF_FREQUENCIES["5"]).toEqual([770, 1336]);
    expect(DTMF_FREQUENCIES["9"]).toEqual([852, 1477]);
    expect(DTMF_FREQUENCIES["0"]).toEqual([941, 1336]);
    expect(DTMF_FREQUENCIES["*"]).toEqual([941, 1209]);
    expect(DTMF_FREQUENCIES["#"]).toEqual([941, 1477]);
  });

  it("uses exactly four row and three column frequencies", () => {
    const rows = new Set(Object.values(DTMF_FREQUENCIES).map(([r]) => r));
    const cols = new Set(Object.values(DTMF_FREQUENCIES).map(([, c]) => c));
    expect([...rows].sort()).toEqual([697, 770, 852, 941]);
    expect([...cols].sort()).toEqual([1209, 1336, 1477]);
  });

  it("keypad layout covers 12 keys and rejects unknown digits", () => {
    expect(KEYPAD_LAYOUT).toHaveLength(12);
    expect(KEYPAD_LAYOUT.every((k) => dtmfPair(k) !== null)).toBe(true);
    expect(dtmfPair("A")).toBeNull();
  });

  it("demo PIN is the 4-digit Biscuit record", () => {
    expect(DEMO_PIN).toMatch(/^\d{4}$/);
    expect(DEMO_PIN).toBe("2409");
  });
});

// ------------------------------------------------------------ speech / barge-in

describe("simulated speech", () => {
  it("OS speech synthesis is muted by default", () => {
    expect(DEFAULT_OS_VOICE_MUTED).toBe(true);
    expect(new SimSpeaker({ synth: null }).muted).toBe(true);
  });

  it("never calls speechSynthesis while muted", () => {
    let spoken = 0;
    const synth = { speak: () => void spoken++, cancel: () => undefined };
    const s = new SimSpeaker({ synth, now: () => 0 });
    s.push("Pawline pet emergency line. ", false);
    s.push("Enter your PIN.", true);
    expect(spoken).toBe(0);
  });

  it("spokenPrefix slices at word boundaries from elapsed time", () => {
    const text = "Half a bar of dark chocolate is about 171 milligrams.";
    expect(spokenPrefix(text, 0)).toBe("");
    expect(spokenPrefix(text, 1000)).toBe("Half a bar of");
    expect(spokenPrefix(text, 60_000)).toBe(text);
    expect(spokenPrefix(text, 1000, 30)).toBe("Half a bar of dark chocolate");
  });

  it("spokenRatio is clamped to 0..1", () => {
    expect(spokenRatio("abc", -5)).toBe(0);
    expect(spokenRatio("x".repeat(SIM_CHARS_PER_SECOND), 500)).toBeCloseTo(0.5);
    expect(spokenRatio("abc", 99_999)).toBe(1);
  });

  it("interrupt reports utteranceUntilInterrupt and duration, then stops", () => {
    let t = 0;
    let cancelled = 0;
    const s = new SimSpeaker({ now: () => t, synth: { speak: () => undefined, cancel: () => void cancelled++ } });
    s.push("Okay. Half a bar of seventy percent dark chocolate is about 171 milligrams of theobromine.", true);
    t = 2000;
    expect(s.speaking).toBe(true);
    const cut = s.interrupt()!;
    expect(cut.durationUntilInterruptMs).toBe(2000);
    expect(cut.utteranceUntilInterrupt).toBe("Okay. Half a bar of seventy");
    expect(s.speaking).toBe(false);
    expect(s.interrupt()).toBeNull();
    expect(cancelled).toBe(1);
  });

  it("a new utterance after completion starts a fresh clock", () => {
    let t = 0;
    const s = new SimSpeaker({ now: () => t, synth: null });
    s.push("Short.", true);
    t = 10_000;
    expect(s.speaking).toBe(false);
    s.push("Next reply.", true);
    expect(s.text).toBe("Next reply.");
    expect(s.speaking).toBe(true);
  });
});

// ------------------------------------------------------------------ meter

describe("ToxinMeter projection", () => {
  it("scale ends at 1.5× the top threshold for dark chocolate", () => {
    expect(scaleMaxFor(DEFAULT_BANDS)).toBe(90);
    expect(scaleMaxFor(DEFAULT_BANDS, 68.5, 17.1)).toBe(90);
  });

  it("scale stretches so an off-chart dose stays visible", () => {
    const max = scaleMaxFor(DEFAULT_BANDS, 150);
    expect(max).toBeGreaterThanOrEqual(150 * 1.08);
    expect(valueToX(150, max, 0, 100)).toBeLessThan(100);
  });

  it("valueToX maps linearly and clamps to the track", () => {
    expect(valueToX(0, 90, 10, 100)).toBe(10);
    expect(valueToX(45, 90, 10, 100)).toBe(55);
    expect(valueToX(500, 90, 10, 100)).toBe(100);
    expect(valueToX(-3, 90, 10, 100)).toBe(10);
  });

  it("projects contiguous calibrated bands SAFE | MILD GI | CARDIAC | SEIZURE / CRITICAL", () => {
    const p = projectBands(DEFAULT_BANDS, 90, 0, 450);
    expect(p.map((b) => b.label)).toEqual(["SAFE", "MILD GI", "CARDIAC", "SEIZURE / CRITICAL"]);
    expect(p.map((b) => b.x)).toEqual([0, 100, 200, 300]);
    expect(p.map((b) => b.width)).toEqual([100, 100, 100, 150]);
    for (let i = 1; i < p.length; i++) expect(p[i].x).toBe(p[i - 1].x + p[i - 1].width);
  });

  it("bandAt lands Rev 1 in SAFE and Rev 2 in SEIZURE / CRITICAL", () => {
    expect(bandAt(DEFAULT_BANDS, 17.1).label).toBe("SAFE");
    expect(bandAt(DEFAULT_BANDS, 20).label).toBe("MILD GI");
    expect(bandAt(DEFAULT_BANDS, 68.5).tier).toBe("CRITICAL_ER");
  });

  it("ticks include zero, every threshold and the scale end", () => {
    expect(ticksFor(DEFAULT_BANDS, 90)).toEqual([0, 20, 40, 60, 90]);
  });

  it("spectrum renders the bead, the Rev 1 ghost and the Rev 1 → Rev 2 delta", () => {
    const out = html(createElement(DoseSpectrum, { assessment: assessment(), previousDose: 17.1, previousRevision: 1 }));
    expect(out).toContain('data-testid="needle"');
    expect(out).toContain('data-testid="rev-prev"');
    expect(out).toContain('data-testid="dose-jump"');
    expect(out).toMatch(/Rev 1 \(17\.1\).*→.*Rev 2 \(68\.5\)/);
    expect(out).toContain("+51.4");
    for (const t of ["Safe", "Mild GI", "Cardiac", "Seizure / critical"]) expect(out).toContain(t);
    expect(out).toContain("90 mg/kg");
  });

  it("places the bead at the projected percentage and draws a continuous gradient", () => {
    const out = html(createElement(DoseSpectrum, { assessment: assessment() }));
    expect(out).toContain(`left:${valueToX(68.5, 90, 0, 100)}%`);
    expect(out).toContain("linear-gradient(90deg");
    expect(out).not.toContain("dose-jump");
  });

  it("spectrum colour stops run sage → amber → coral → crimson at band midpoints", () => {
    const stops = spectrumStops(DEFAULT_BANDS, 90);
    expect(stops.map((x) => x.color)).toEqual(["#2E9E6B", "#2E9E6B", "#E59A24", "#E05A3F", "#C0312B", "#C0312B"]);
    expect(stops.map((x) => x.at)).toEqual([0, 11.1, 33.3, 55.6, 83.3, 100]);
    expect(spectrumGradient(DEFAULT_BANDS, 90)).toBe("linear-gradient(90deg, #2E9E6B 0%, #2E9E6B 11.1%, #E59A24 33.3%, #E05A3F 55.6%, #C0312B 83.3%, #C0312B 100%)");
  });

  it("idle hero shows reference bands with no bead and a calm headline", () => {
    const out = html(createElement(ClinicalHero, { assessment: null, caseData: null, pet: null }));
    expect(out).toContain("Ready for the next caller");
    expect(out).toContain("No active case · Line idle");
    expect(out).toContain("Seizure / critical");
    expect(out).not.toContain('data-testid="needle"');
  });

  it("Rev 2 hero reads like a clinical summary", () => {
    const out = html(createElement(ClinicalHero, { assessment: assessment(), caseData: CASE, pet: PET, previousDose: 17.1, previousRevision: 1 }));
    expect(out).toContain("Biscuit needs the ER now");
    expect(out).toContain("Critical ER priority · Case PAW-4091 · Rev 2");
    expect(out).toContain(">68.5<");
    expect(out).toContain("Emesis contraindicated");
    expect(heroSummary(assessment(), CASE)).toEqual([
      "2 bars of 70% dark chocolate (684 mg theobromine)",
      "Ingested ~16 min ago",
      "Simulated bay CAS-R1 (demo) at Cascade 24h Vet ER",
    ]);
  });

  it("emesis callout distinguishes contraindicated from vet-directed", () => {
    expect(emesisCallout(assessment())).toEqual({ text: "Emesis contraindicated", crit: true });
    const ok = assessment({ emesis: { homeInduction: false, instruction: "", vetMayConsider: true, contraindications: [], windowMinutes: 120, windowRemainingMin: 90 } });
    expect(emesisCallout(ok)).toEqual({ text: "Emesis vet-directed only · 90 min window", crit: false });
    expect(emesisCallout(null)).toBeNull();
  });

  it("dose-independent toxins (lily in a cat) show Any exposure instead of a bead", () => {
    const lily = assessment({
      toxin: "lilies", toxinName: "lily", anyExposure: true, band: "EMERGENCY · KIDNEY INJURY", species: "cat",
      bands: [{ label: "EMERGENCY · KIDNEY INJURY", start: 0, tier: "CRITICAL_ER" }],
    });
    const out = html(createElement(ClinicalHero, { assessment: lily, caseData: null, pet: null }));
    expect(out).toContain(">Any<");
    expect(out).toContain("Any exposure is Emergency · kidney injury");
    expect(out).not.toContain('data-testid="needle"');
  });

  it("sentence-cases band labels but keeps clinical acronyms", () => {
    expect(sentenceCase("SEIZURE / CRITICAL")).toBe("Seizure / critical");
    expect(sentenceCase("MILD GI")).toBe("Mild GI");
    expect(TIER_LABEL.CRITICAL_ER).toBe("Critical ER");
    expect(TIER_PRIORITY.CRITICAL_ER).toBe("Critical ER priority");
    expect(tierHeadline("SAFE_MONITOR", null)).toBe("This pet can be watched at home");
  });

  it("tier tones map to the clinical palette roles", () => {
    expect(TIER_TONE).toEqual({ SAFE_MONITOR: "safe", VET_CALLBACK: "caution", URGENT_ER: "urgent", CRITICAL_ER: "critical" });
  });
});

// --------------------------------------------------------------- ER clinics

describe("ER clinic strips", () => {
  it("clinic labels are never truncated", () => {
    for (const c of CLINICS) expect(clinicLabel(c)).toBe(c.name);
    expect(clinicLabel({ name: "Harborview Animal Urgent Care" })).not.toMatch(/…|\.\.\./);
  });

  it("renders all three full clinic names with distance, wait, capability and the held bay", () => {
    const out = html(createElement(ErBayMap, { clinics: CLINICS, caseData: CASE }));
    for (const c of CLINICS) expect(out).toContain(c.name);
    expect(out.match(/data-testid="clinic"/g)).toHaveLength(3);
    expect(out.match(/data-testid="pin"/g)).toHaveLength(3);
    expect(out).toContain("8 min wait");
    expect(out).toContain("Demo ER Directory · Seattle 555 (Simulated Hold)");
    expect(out).toContain(">Dialysis<");
    expect(out).toContain("Sim. bay CAS-R1 · P1");
    expect(out).toContain('data-testid="route"');
    expect(out).toContain("Lake Union");
    expect(out).toContain("Seattle 555 (Simulated Hold)");
    expect(out).toContain("Demo caller");
  });

  it("pin labels and route geometry", () => {
    expect(CLINICS.map(pinLabel)).toEqual(["Cascade", "Harborview", "Metro"]);
    expect(pinLabel({ name: "Lake Union 24/7 Pet ER" })).toBe("Lake Union");
    expect(routePath({ x: 0, y: 0 }, { x: 100, y: 0 })).toBe("M 0 0 Q 50 22 100 0");
  });

  it("clinic-name CSS wraps instead of clipping", () => {
    const rule = css.match(/\.clinic-name\s*\{[^}]*\}/)?.[0] ?? "";
    expect(rule).toContain("white-space: normal");
    expect(rule).not.toMatch(/text-overflow|nowrap/);
  });

  it("map pins stay inside the frame", () => {
    for (const c of [...CLINICS, { map_x: -1, map_y: 2 }]) {
      const p = projectClinic(c, MAP_W, MAP_H, MAP_PAD);
      expect(p.x).toBeGreaterThanOrEqual(MAP_PAD);
      expect(p.x).toBeLessThanOrEqual(MAP_W - MAP_PAD);
      expect(p.y).toBeGreaterThanOrEqual(MAP_PAD);
      expect(p.y).toBeLessThanOrEqual(MAP_H - MAP_PAD);
    }
    expect(clinicMeta(CLINICS[1])).toBe("5.4 mi · 15 min wait · O₂");
  });
});

// ---------------------------------------------------------- snapshot parsing

describe("snapshot normalization", () => {
  it("rejects frames without a session id", () => {
    expect(normalizeSnapshot(null)).toBeNull();
    expect(normalizeSnapshot({})).toBeNull();
    expect(normalizeSnapshot([])).toBeNull();
  });

  it("fills safe defaults for partial snapshots", () => {
    const s = normalizeSnapshot({ sessionId: "SIM-1" })!;
    expect(s.mode).toBe("sim");
    expect(s.status).toBe("active");
    expect(s.language).toBe("en-US");
    expect(s.pin).toEqual({ buffer: "", failures: 0, remaining: 5, lockedFor: 0, verified: false });
    expect(s.tools).toEqual([]);
    expect(s.case).toBeNull();
  });

  it("sanitizes PIN buffer and filters unknown transcript roles", () => {
    const s = normalizeSnapshot({
      sessionId: "SIM-2", status: "handoff", mode: "twilio",
      pin: { buffer: "31a0", lockedFor: -4, verified: true },
      transcript: [{ id: 1, role: "agent", text: "hi" }, { id: 2, role: "hacker", text: "x" }, { id: 3, role: "caller" }],
    })!;
    expect(s.pin.buffer).toBe("310");
    expect(s.pin.lockedFor).toBe(0);
    expect(s.transcript).toHaveLength(1);
    expect(s.transcript[0].rolledBack).toBeNull();
    expect(s.status).toBe("handoff");
    expect(s.mode).toBe("twilio");
  });

  it("preserves masked phone keypad progress", () => {
    expect(normalizeSnapshot({ sessionId: "phone", pin: { buffer: "•••" } })?.pin.buffer).toBe("•••");
  });

  it("parses console WebSocket messages", () => {
    expect(parseConsoleMessage('{"type":"waiting","sessionId":"x"}')).toBe("waiting");
    expect(parseConsoleMessage("not json")).toBeNull();
    const s = parseConsoleMessage(JSON.stringify({ type: "snapshot", session: { sessionId: "SIM-9", language: "es-US" } }));
    expect(s && s !== "waiting" ? s.language : null).toBe("es-US");
  });
});

// ------------------------------------------------------------- revision diff

describe("revision diff", () => {
  it("parses Rev 1 → Rev 2 rows with direction", () => {
    const rows = parseRevisionDiff(REVISIONS[1].diff);
    expect(rows.map((r) => r.field)).toEqual(["doseMgKg", "tier", "erBayPriority", "erBayCode"]);
    expect(rows[0]).toMatchObject({ before: "17.1 mg/kg", after: "68.5 mg/kg", direction: "up" });
    expect(rows[1].direction).toBe("up");
    expect(rows[2]).toMatchObject({ before: "P4", after: "P1", direction: "up" });
    expect(rows[3].direction).toBe("changed");
  });

  it("tolerates malformed diffs and formats empty values", () => {
    expect(parseRevisionDiff(null)).toEqual([]);
    expect(parseRevisionDiff([{ foo: 1 } as never])).toEqual([]);
    expect(formatDiffValue("tier", null)).toBe("—");
    expect(formatDiffValue("totalMg", 683.6)).toBe("684 mg");
    expect(parseRevisionDiff([{ field: "doseMgKg", before: 68.5, after: 17.1 }])[0].direction).toBe("down");
  });

  it("latestDiff only exists from revision 2 onward", () => {
    expect(latestDiff([REVISIONS[0]])).toBeNull();
    expect(latestDiff(REVISIONS)).toMatchObject({ from: 1, to: 2 });
  });

  it("labels diff fields in plain English and ranks the loudest first", () => {
    const rows = rankDiffRows(parseRevisionDiff([...REVISIONS[1].diff, { field: "symptoms", before: "none reported", after: "tremors" }]));
    expect(rows.map((r) => r.label)).toEqual(["Dose", "Priority", "Signs", "Triage level", "ER bay"]);
    expect(rows[3]).toMatchObject({ before: "Safe to monitor", after: "Critical ER" });
    expect(rows[2]).toMatchObject({ before: "None", after: "tremors" });
  });

  it("keeps a substance correction short enough for one line and doesn't repeat total milligrams", () => {
    const diff = [
      ...REVISIONS[1].diff,
      { field: "toxinName", before: "70% dark chocolate", after: "unsweetened baking chocolate" },
      { field: "totalMg", before: 1026, after: 1560 },
    ];
    const out = html(createElement(CaseCard, { caseData: CASE, pet: null, assessment: assessment(), revisions: [REVISIONS[0], { ...REVISIONS[1], diff }] }));
    expect(out).toContain("<s>70% dark</s>");
    expect(out).toContain("<strong>baking chocolate</strong>");
    expect(out).toContain("Also updated: triage level, ER bay</p>");
  });

  it("case card shows facts and what changed in Rev 2", () => {
    const out = html(createElement(CaseCard, { caseData: CASE, pet: null, assessment: assessment(), revisions: REVISIONS }));
    expect(out).toContain("Case PAW-4091");
    expect(out).toContain("What changed in Rev 2");
    expect(out).toContain("17.1 mg/kg");
    expect(out).toContain("68.5 mg/kg");
    expect(out).toContain("allergy: Sulfa drugs");
    expect(out).toContain("Also updated: ER bay");
  });
});

// ---------------------------------------------------------------- misc UI

describe("console helpers", () => {
  it("weight conversions match the demo records", () => {
    expect(lbToKg(22)).toBe(9.98);
    expect(lbToKg(9.5)).toBe(4.31);
    expect(kgToLb(9.98)).toBe(22);
  });

  it("formats clocks and languages", () => {
    expect(ingestionClock(15.6)).toBe("T+00:15");
    expect(ingestionClock(135)).toBe("T+02:15");
    expect(ingestionClock(null)).toBe("T+--:--");
    expect(callTimer(83)).toBe("01:23");
    expect(langLabel("es-US")).toBe("ES-US");
    expect(langLabel("en-US")).toBe("EN-US");
  });

  it("builds ws URLs and console auth subprotocols", () => {
    expect(wsBase({ protocol: "https:", host: "pawline.fly.dev" })).toBe("wss://pawline.fly.dev");
    expect(wsBase({ protocol: "http:", host: "localhost:8000" })).toBe("ws://localhost:8000");
    expect(consoleProtocols("abc123")).toEqual(["pawline.console", "auth.abc123"]);
    expect(consoleProtocols("bad key,with")).toEqual(["pawline.console"]);
    expect(consoleProtocols(null)).toEqual(["pawline.console"]);
  });

  it("voice level is dark when idle and bounded when active", () => {
    expect(ledLevel(false, 10)).toBe(0);
    for (let t = 0; t < 50; t++) {
      const v = ledLevel(true, t);
      expect(v).toBeGreaterThanOrEqual(3);
      expect(v).toBeLessThanOrEqual(LED_SEGMENTS);
      for (const h of capsuleBars(true, t)) {
        expect(h).toBeGreaterThan(0);
        expect(h).toBeLessThanOrEqual(1);
      }
    }
    expect(new Set(capsuleBars(false, 3))).toEqual(new Set([0.12]));
  });

  it("tool feed summaries show dose and tier", () => {
    const t: ToolEntry = { id: 3, name: "calculate_toxin_risk", args: {}, result: { doseMgKg: 68.5, tier: "CRITICAL_ER" }, latencyMs: 0.4, ok: true, at: 0 };
    expect(summarizeTool(t)).toBe("68.5 mg/kg → CRITICAL_ER");
    const locked: ToolEntry = { ...t, name: "lookup_pet_record", ok: false, result: { locked: true, retryInSeconds: 60 } };
    expect(summarizeTool(locked)).toBe("locked · retry 60s");
  });

  it("protocol inspector summarizes relay frames and renders preflight + live caption drill", () => {
    expect(frameSummary({ dir: "out", at: 0, data: { type: "language", ttsLanguage: "es-US", transcriptionLanguage: "es-US" } })).toBe("tts=es-US stt=es-US");
    expect(frameSummary({ dir: "out", at: 0, data: { type: "end", handoffData: "{}" } })).toContain("/twiml/handoff");
    expect(frameSummary({ dir: "in", at: 0, data: { type: "interrupt", durationUntilInterruptMs: 9300, utteranceUntilInterrupt: "abc" } })).toBe('@9300ms "abc"');
    expect(frameSummary({ dir: "in", at: 0, data: { type: "prompt", voicePrompt: "my pin", last: false } })).toBe("Interim speech");

    const out = html(createElement(Inspector, {
      open: true,
      onClose: noop,
      frames: [],
      sessionId: "SIM-PAW-1",
      consoleKey: "",
      onConsoleKey: noop,
      onReset: noop,
      health: null,
      canPartial: true,
      onTestPartialCaption: noop,
      initialPreflight: {
        version: "2.10.0",
        status: "ready",
        webhookSignature: "enforced",
        conversationRelay: { path: "/ws/relay", status: "registered", simulator: "disabled" },
        voiceSdk: "configured",
        llm: { requested: "openai", active: "openai", status: "configured" },
        sqlite: { write: "ok" },
        sms: "configured",
        erTransfer: "configured",
      },
    }));
    expect(out).toContain('id="sim-partial-caption"');
    expect(out).toContain("Test Live Caption");
    expect(out).toContain('id="preflight-card"');
    expect(out).toContain('id="preflight-refresh"');
    expect(out).toContain("LIVE READY");
    expect(out).toContain("HMAC · enforced");
    expect(out).toContain("WSS · /ws/relay");
    expect(out).toContain("SQLite WAL · ok");
  });

  it("shows WAL disabled even when the probe can write", () => {
    const out = html(createElement(Inspector, {
      open: true, onClose: noop, frames: [], sessionId: null, consoleKey: "", onConsoleKey: noop,
      onReset: noop, health: null,
      initialPreflight: {
        version: "test", status: "degraded", webhookSignature: "enforced",
        conversationRelay: { path: "/ws/relay", status: "registered", simulator: "disabled" },
        voiceSdk: "demo", llm: { requested: "auto", active: "mock", status: "demo" },
        sqlite: { write: "ok", wal: false }, sms: "demo", erTransfer: "fallback",
      },
    }));
    expect(out).toContain("SQLite WAL · off");
    expect(out).toContain("DEGRADED");
  });

  it("SMS & vet handoff tab shows the phone preview and the whisper briefing", () => {
    const out = html(
      createElement(SmsHandoff, {
        sms: [{ caseId: "PAW-4091", revision: 2, to: null, status: "preview", sid: null, body: "PAWLINE PAW-4091 Rev 2", at: 0 }],
        handoff: HANDOFF,
      }),
    );
    expect(out).toContain("Owner SMS care card");
    expect(out).toContain("PAWLINE PAW-4091 Rev 2");
    expect(out).toContain("Preview · Twilio SMS not configured");
    expect(out).toContain("On-call ER vet briefing");
    expect(out).toContain("&lt;Connect action=&quot;/twiml/handoff&quot;&gt;");
    expect(out).toContain("&lt;Dial action=&quot;/twilio/dial-status&quot;&gt;");
    expect(out).toContain("&lt;Number url=&quot;/twilio/vet-whisper&quot;&gt;");
    expect(out).toContain("&lt;Gather numDigits=&quot;1&quot;&gt;");
    expect(out).toContain("Pawline E R briefing.");
    expect(out).toContain("Bridging (Whispering Rev 2 to Vet)");
    expect(out).not.toContain("Vet Pressed 1");
  });

  it("transcript shows the redacted live caption, strikes through rolled-back speech, and tags languages", () => {
    const out = html(createElement(Transcript, {
      entries: TRANSCRIPT, partialPrompt: "My PIN is ••", progress: IDLE_PROGRESS,
      language: "en-US", canSend: true, onSend: noop,
    }));
    expect(out).toContain("Caller speaking…");
    expect(out).toContain("My PIN is ••");
    expect(out).toContain('<del class="rolled"');
    expect(out).toContain("about 171 milligrams");
    expect(out).toContain("Cut in at 2.1s");
    expect(out).toContain("EN-US");
    expect(out).toContain("Caller · keypad");
  });

  it("latest exchange surfaces the barge-in line and the rolled-back count", () => {
    const { caller, cut } = latestExchange(TRANSCRIPT);
    expect(caller?.id).toBe(5);
    expect(cut?.id).toBe(4);
    const out = html(createElement(LatestExchange, { entries: TRANSCRIPT, onOpen: noop }));
    expect(out).toContain("he actually ate TWO bars");
    expect(out).toContain(`>${TRANSCRIPT[3].rolledBack!.length}<`);
    expect(out).toContain("View full transcript →");
  });

  it("audit log lists every tool with latency", () => {
    const tools: ToolEntry[] = [
      { id: 1, name: "lookup_pet_record", args: { pin: "3104" }, result: { pet: { name: "Biscuit", species: "dog", weightKg: 9.98 } }, latencyMs: 0.21, ok: true, at: 0 },
      { id: 2, name: "escalate_er_vet_handoff", args: {}, result: { connectAction: "/twiml/handoff" }, latencyMs: 0.05, ok: true, at: 0 },
    ];
    const out = html(createElement(AuditLog, { tools }));
    expect(out).toContain("Audited tool calls");
    expect(out).toContain("lookup_pet_record");
    expect(out).toContain("Biscuit · dog · 9.98 kg");
    expect(out).toContain("0.21 ms");
    expect(out).toContain("2 logged");
  });

  it("patient card shows the portrait and natural sentence-case profile", () => {
    const out = html(createElement(PatientCard, { pet: PET, caseData: null }));
    expect(out).toContain('data-testid="portrait"');
    expect(out).toContain("Biscuit");
    expect(out).toContain("· Golden Retriever");
    expect(out).toContain("11 mo");
    expect(out).toContain("Allergy: Sulfa drugs");
    const idle = html(createElement(PatientCard, { pet: null, caseData: null }));
    expect(idle.match(/data-testid="portrait"/g)).toHaveLength(2);
  });

  it("portraits are multi-tone illustrations with unique gradient ids", () => {
    const dog = html(createElement(PetPortrait, { species: "dog" }));
    const cat = html(createElement(PetPortrait, { species: "cat" }));
    for (const svg of [dog, cat]) {
      expect(svg).toContain("<radialGradient");
      expect((svg.match(/<path/g) ?? []).length).toBeGreaterThan(15);
    }
    expect(dog).toContain("Golden retriever");
    expect(cat).toContain("Grey and white cat");
  });

  it("voice module: Answer Line (Demo) when idle, Hang Up + Barge-In on a call, keypad collapses once verified", () => {
    const base = {
      via: "sim" as const, elapsed: 29, progress: IDLE_PROGRESS, micActive: false, tick: 0, pin: EMPTY_PIN, pinEcho: "",
      language: "en-US", notice: null, onAnswer: noop, onHangup: noop, onTwilio: noop, onTalkStart: noop, onTalkEnd: noop, onBargeIn: noop, onKey: noop,
    };
    const idle = html(createElement(VoiceLine, { ...base, line: "idle" }));
    expect(idle).toContain("Answer Line (Demo)");
    expect(idle).not.toContain("Barge-In");
    expect(idle.match(/class="key"/g)).toHaveLength(12);
    const live = html(createElement(VoiceLine, { ...base, line: "live", pin: { ...EMPTY_PIN, verified: true }, pinEcho: "••••" }));
    expect(live).toContain("Hang Up");
    expect(live).toContain("Barge-In");
    expect(live).toContain("Hold to Talk");
    expect(live).toContain("Verified");
    expect(live).not.toContain('class="key"');
    expect(live).toContain("00:29");
  });

  it("three cues end with the barge-in correction", () => {
    expect(CUES.map((c) => c.step)).toEqual([1, 2, 3]);
    expect(DEMO_CUT_IN).toMatch(/baking chocolate/);
    expect(DEMO_CUT_IN).toMatch(/shaking/);
  });
});

// ----------------------------------------------------------- CSS hygiene

describe("v2 craft checks", () => {
  const rule = (sel: string) => css.match(new RegExp(`(^|\\n)${sel.replace(/[.*+?^${}()|[\]\\]/g, "\\$&")}\\s*\\{[^}]*\\}`))?.[0] ?? "";

  it("has zero uppercase or wide-tracked section labels", () => {
    expect(css).not.toMatch(/text-transform\s*:\s*uppercase/);
    for (const m of css.matchAll(/letter-spacing\s*:\s*(-?[\d.]+)em/g)) expect(Number(m[1])).toBeLessThanOrEqual(0.08);
    expect(rule(".section-head h2")).toContain("var(--serif)");
    expect(rule(".section-head h2")).not.toContain("var(--mono)");
  });

  it("rendered headings are sentence case, never ALL CAPS", () => {
    const pages = [
      html(createElement(ClinicalHero, { assessment: assessment(), caseData: CASE, pet: PET })),
      html(createElement(ErBayMap, { clinics: CLINICS, caseData: CASE })),
      html(createElement(CaseCard, { caseData: CASE, pet: PET, assessment: assessment(), revisions: REVISIONS })),
      html(createElement(SmsHandoff, { sms: [], handoff: HANDOFF })),
      html(createElement(AuditLog, { tools: [] })),
      html(createElement(Transcript, { entries: [], partialPrompt: null, progress: IDLE_PROGRESS, language: "en-US", canSend: false, onSend: noop })),
    ].join("");
    const headings = [...pages.matchAll(/<h[1-3][^>]*>([\s\S]*?)<\/h[1-3]>/g)].map((m) => m[1].replace(/<[^>]+>/g, "").trim());
    expect(headings.length).toBeGreaterThanOrEqual(8);
    for (const h of headings) {
      const words = h.split(/\s+/).filter((w) => /^[A-Za-z]{4,}$/.test(w));
      expect(words.every((w) => w !== w.toUpperCase())).toBe(true);
    }
  });

  it("has zero border-left severity stripes", () => {
    expect(css).not.toMatch(/border-left\s*:/);
    expect(css).not.toMatch(/border-inline-start\s*:/);
  });

  it("has no purple or neon colours", () => {
    const lower = css.toLowerCase();
    expect(lower).not.toMatch(/#(?:7c3aed|8b5cf6|a855f7|6d28d9|9333ea|c084fc|00ffff|39ff14|ff00ff|0ff\b|f0f\b)/);
    for (const m of lower.matchAll(/rgba?\(([^)]+)\)/g)) {
      const [r, g, b] = m[1].split(",").map((v) => Number(v.trim()));
      expect(r > 150 && b > 150 && g < 100).toBe(false);
    }
  });

  it("uses soft layered elevation instead of glow", () => {
    expect(css).toContain("0 1px 2px rgba(15, 23, 42, 0.04), 0 8px 24px rgba(15, 23, 42, 0.06)");
    for (const m of css.matchAll(/box-shadow\s*:\s*([^;]+);/g)) {
      expect(m[1]).not.toMatch(/0 0 \d{2,}px/);
      expect(m[1]).not.toMatch(/rgba\(\s*(?:0|15|23)[^)]*,\s*0?\.[4-9]/);
    }
    expect(rule(".patient")).toMatch(/border-radius:\s*16px/);
    expect(rule(".er-card")).toMatch(/border-radius:\s*18px/);
  });

  it("defines the warm consumer-care palette and bundled fonts", () => {
    for (const hex of ["#f4f2ec", "#ffffff", "#fafaf8", "#172026", "#0b5d51", "#2e9e6b", "#e59a24", "#e05a3f", "#c0312b", "#cfe4ee", "#d8ead3"]) {
      expect(css.toLowerCase()).toContain(hex);
    }
    expect(css).toMatch(/"Fraunces Variable"/);
    expect(css).toMatch(/"Plus Jakarta Sans Variable"/);
    expect(rule(".app")).toContain("330px");
    expect(rule(".rail")).toContain("var(--linen)");
  });

  it("clinic names and the spectrum track never clip", () => {
    expect(rule(".clinic-name")).not.toMatch(/text-overflow|nowrap/);
    expect(rule(".track")).toMatch(/height:\s*14px/);
    expect(css).not.toMatch(/\.clinic-name[^{]*\{[^}]*overflow:\s*hidden/);
  });

  it("OS speech stays muted by default", () => {
    expect(DEFAULT_OS_VOICE_MUTED).toBe(true);
  });

  it("Inspector Hide tokens toggle filters verbose outbound text frames", () => {
    const frames = [
      { dir: "in" as const, data: { type: "prompt", voicePrompt: "Biscuit ate dark chocolate" }, at: 1 },
      { dir: "out" as const, data: { type: "text", token: "Calculating dose..." }, at: 2 },
    ];
    const hidden = html(createElement(Inspector, {
      open: true,
      onClose: noop,
      frames,
      sessionId: "SIM-1",
      consoleKey: "",
      onConsoleKey: noop,
      onReset: noop,
      health: null,
      initialHideTokens: true,
    }));
    expect(hidden).toContain("Hide tokens");
    expect(hidden).toContain("Biscuit ate dark chocolate");
    expect(hidden).not.toContain("Calculating dose...");
  });
});

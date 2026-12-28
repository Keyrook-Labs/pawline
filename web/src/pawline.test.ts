import { readFileSync } from "node:fs";
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";
import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it } from "vitest";
import { CareCards } from "./components/CareCards";
import { ErBayMap, MAP_H, MAP_W } from "./components/ErBayMap";
import { frameSummary } from "./components/Inspector";
import { summarizeTool } from "./components/ToolFeed";
import { METER_X0, METER_X1, ToxinMeter } from "./components/ToxinMeter";
import { TriageChart } from "./components/TriageChart";
import { LED_SEGMENTS, ledLevel } from "./components/VoiceLine";
import { CUES, DEMO_CUT_IN, DEMO_PIN } from "./lib/demo";
import { formatDiffValue, latestDiff, parseRevisionDiff } from "./lib/diff";
import { DTMF_FREQUENCIES, KEYPAD_LAYOUT, dtmfPair } from "./lib/dtmf";
import { callTimer, consoleProtocols, ingestionClock, kgToLb, langLabel, lbToKg, wsBase } from "./lib/format";
import {
  DEFAULT_BANDS, TIER_TONE, bandAt, clinicLabel, clinicMeta, projectBands, projectClinic, scaleMaxFor, ticksFor, valueToX,
} from "./lib/meter";
import { normalizeSnapshot, parseConsoleMessage } from "./lib/snapshot";
import { DEFAULT_OS_VOICE_MUTED, SIM_CHARS_PER_SECOND, SimSpeaker, spokenPrefix, spokenRatio } from "./lib/speech";
import type { Assessment, CaseData, Clinic, Revision, ToolEntry } from "./lib/types";

const here = dirname(fileURLToPath(import.meta.url));
const css = readFileSync(join(here, "styles.css"), "utf8");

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
    expect(DEMO_PIN).toBe("3104");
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

  it("renders the needle, the Rev 1 marker and the dose-jump arrow", () => {
    const html = renderToStaticMarkup(createElement(ToxinMeter, { assessment: assessment(), previousDose: 17.1, previousRevision: 1 }));
    expect(html).toContain('data-testid="needle"');
    expect(html).toContain('data-testid="rev-prev"');
    expect(html).toContain('data-testid="dose-jump"');
    expect(html).toContain("REV 1 · 17.1");
    expect(html).toContain("REV 2 · 68.5");
    expect(html).toContain("+51.4 mg/kg");
    expect(html).toContain("22.0 lb ↔ 9.98 kg");
    expect(html).toContain("T+00:16");
    expect(html).toContain("Contraindicated");
  });

  it("places the needle at the projected x coordinate", () => {
    const html = renderToStaticMarkup(createElement(ToxinMeter, { assessment: assessment() }));
    const x = valueToX(68.5, 90, METER_X0, METER_X1);
    expect(html).toContain(`x1="${x}"`);
    expect(html).not.toContain("dose-jump");
  });

  it("idle meter shows reference bands with no needle", () => {
    const html = renderToStaticMarkup(createElement(ToxinMeter, { assessment: null }));
    expect(html).toContain("SEIZURE / CRITICAL");
    expect(html).not.toContain('data-testid="needle"');
    expect(html).toContain("awaiting calculate_toxin_risk");
  });

  it("dose-independent toxins (lily in a cat) show ANY exposure instead of a needle", () => {
    const lily = assessment({
      toxin: "lilies", anyExposure: true, band: "EMERGENCY · KIDNEY INJURY", species: "cat",
      bands: [{ label: "EMERGENCY · KIDNEY INJURY", start: 0, tier: "CRITICAL_ER" }],
    });
    const html = renderToStaticMarkup(createElement(ToxinMeter, { assessment: lily }));
    expect(html).toContain("ANY");
    expect(html).not.toContain('data-testid="needle"');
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

  it("renders all three full clinic names with distance, wait and capability", () => {
    const html = renderToStaticMarkup(createElement(ErBayMap, { clinics: CLINICS, caseData: CASE }));
    for (const c of CLINICS) expect(html).toContain(c.name);
    expect(html.match(/data-testid="clinic"/g)).toHaveLength(3);
    expect(html).toContain("3.1 mi · 8 min wait · O₂");
    expect(html).toContain("8.2 mi · 22 min wait · O₂ · Dialysis");
    expect(html).toContain("BAY CAS-R1 HELD · P1");
  });

  it("clinic-name CSS wraps instead of clipping", () => {
    const rule = css.match(/\.clinic-name\s*\{[^}]*\}/)?.[0] ?? "";
    expect(rule).toContain("white-space: normal");
    expect(rule).not.toMatch(/text-overflow|nowrap/);
  });

  it("map pins stay inside the frame", () => {
    for (const c of [...CLINICS, { map_x: -1, map_y: 2 }]) {
      const p = projectClinic(c, MAP_W, MAP_H);
      expect(p.x).toBeGreaterThanOrEqual(0);
      expect(p.x).toBeLessThanOrEqual(MAP_W);
      expect(p.y).toBeGreaterThanOrEqual(0);
      expect(p.y).toBeLessThanOrEqual(MAP_H);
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

  it("triage chart renders the case header and diff table", () => {
    const html = renderToStaticMarkup(
      createElement(TriageChart, { caseData: CASE, pet: null, assessment: assessment(), revisions: REVISIONS }),
    );
    expect(html).toContain("PAW-4091 R2");
    expect(html).toContain("REV 1 → REV 2");
    expect(html).toContain("17.1 mg/kg");
    expect(html).toContain("SAFE_MONITOR");
    expect(html).toContain("allergy: Sulfa drugs");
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

  it("LED bar is dark when idle and bounded when active", () => {
    expect(ledLevel(false, 10)).toBe(0);
    for (let t = 0; t < 50; t++) {
      const v = ledLevel(true, t);
      expect(v).toBeGreaterThanOrEqual(3);
      expect(v).toBeLessThanOrEqual(LED_SEGMENTS);
    }
  });

  it("tool feed summaries show dose and tier", () => {
    const t: ToolEntry = { id: 3, name: "calculate_toxin_risk", args: {}, result: { doseMgKg: 68.5, tier: "CRITICAL_ER" }, latencyMs: 0.4, ok: true, at: 0 };
    expect(summarizeTool(t)).toBe("68.5 mg/kg → CRITICAL_ER");
    const locked: ToolEntry = { ...t, name: "lookup_pet_record", ok: false, result: { locked: true, retryInSeconds: 60 } };
    expect(summarizeTool(locked)).toBe("locked · retry 60s");
  });

  it("protocol inspector summarizes relay frames", () => {
    expect(frameSummary({ dir: "out", at: 0, data: { type: "language", ttsLanguage: "es-US", transcriptionLanguage: "es-US" } })).toBe("tts=es-US stt=es-US");
    expect(frameSummary({ dir: "out", at: 0, data: { type: "end", handoffData: "{}" } })).toContain("/twiml/handoff");
    expect(frameSummary({ dir: "in", at: 0, data: { type: "interrupt", durationUntilInterruptMs: 9300, utteranceUntilInterrupt: "abc" } })).toBe('@9300ms "abc"');
  });

  it("care cards show SMS preview and the whisper briefing", () => {
    const html = renderToStaticMarkup(
      createElement(CareCards, {
        sms: [{ caseId: "PAW-4091", revision: 2, to: null, status: "preview", sid: null, body: "PAWLINE PAW-4091 Rev 2", at: 0 }],
        handoff: { reason: "x", caseId: "PAW-4091", revision: 2, vetLine: "simulated on-call DVM", whisper: "Pawline E R briefing.", handoffData: {}, connectAction: "/twiml/handoff", status: "bridging", at: 0 },
      }),
    );
    expect(html).toContain("PREVIEW");
    expect(html).toContain("Pawline E R briefing.");
    expect(html).toContain("WHISPER");
  });

  it("three cues end with the barge-in correction", () => {
    expect(CUES.map((c) => c.step)).toEqual([1, 2, 3]);
    expect(DEMO_CUT_IN).toMatch(/TWO bars/);
  });
});

// ----------------------------------------------------------- CSS hygiene

describe("CSS anti-slop hygiene", () => {
  it("has zero border-left severity stripes", () => {
    expect(css).not.toMatch(/border-left\s*:/);
    expect(css).not.toMatch(/border-inline-start\s*:/);
  });

  it("has zero blurred drop shadows", () => {
    const shadows = [...css.matchAll(/(?:box-shadow|text-shadow)\s*:\s*([^;]+);/g)].map((m) => m[1].trim());
    for (const s of shadows) {
      if (s === "none") continue;
      const lengths = s.split(/\s+/).filter((p) => /^-?\d/.test(p));
      expect(lengths.length <= 2 || /^0(px)?$/.test(lengths[2])).toBe(true);
    }
    expect(css).not.toMatch(/drop-shadow\(|backdrop-filter|filter:\s*blur/);
  });

  it("has no gradients and no purple or neon colours", () => {
    expect(css).not.toMatch(/gradient\(/);
    expect(css.toLowerCase()).not.toMatch(/#(?:7c3aed|8b5cf6|a855f7|6d28d9|9333ea|00ffff|39ff14)/);
  });

  it("defines the apothecary daylight palette", () => {
    for (const hex of ["#f7f5f0", "#ffffff", "#ddd8cd", "#172026", "#0e6b5e", "#c5760e", "#c0312b", "#1d7f5a"]) {
      expect(css.toLowerCase()).toContain(hex);
    }
    expect(css).toMatch(/"DM Sans"/);
    expect(css).toMatch(/"JetBrains Mono"/);
  });
});

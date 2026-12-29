import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { afterEach, describe, expect, it, vi } from "vitest";
import App from "../App";
import { CaseNote, GuideResult, GuideTable, ToxinGuide } from "../components/ToxinGuide";
import replay from "./replay.fixture.json";
import {
  DEFAULT_FORM, buildCheck, checkToxin, errorText, formFromAssessment, loadCatalog, pickToxin, readNumber,
  speciesSummary,
  type Catalog, type CheckResult, type GuideForm,
} from "./toxGuide";
import fixture from "./toxicology.fixture.json";
import type { Assessment } from "./types";

// `toxicology.fixture.json` is the reference API's own output (tests/test_pawline.py keeps it current).
const catalog = fixture.catalog as unknown as Catalog;
const checks = fixture.checks as unknown as Record<"biscuit" | "catLily", CheckResult>;
const toxin = (key: string) => catalog.toxins.find((t) => t.key === key)!;
const form = (patch: Partial<GuideForm> = {}): GuideForm => ({ ...DEFAULT_FORM, ...patch });
const html = (el: Parameters<typeof renderToStaticMarkup>[0]) => renderToStaticMarkup(el);
const respond = (status: number, body: unknown) => (async () => new Response(JSON.stringify(body), { status })) as typeof fetch;

afterEach(() => vi.unstubAllGlobals());

describe("toxin guide form", () => {
  it("starts from the case on screen", () => {
    const a = replay.biscuit.rev2.assessment as unknown as Assessment;
    expect(formFromAssessment(a)).toEqual({
      toxin: "baking_chocolate", species: "dog", weight: "18", amount: "4", unit: "square", minutes: "15",
    });
  });

  it("restarts the amount at one default unit when the toxin changes", () => {
    const next = pickToxin(form({ species: "cat", weight: "4", amount: "7", unit: "oz" }), toxin("xylitol"));
    expect(next).toMatchObject({ toxin: "xylitol", species: "cat", weight: "4", amount: "1", unit: "piece" });
  });

  it("sends numbers, leaving out what was not entered", () => {
    expect(buildCheck(form({ weight: "18", amount: "3", minutes: "15" }), toxin("dark_chocolate"))).toEqual({
      payload: { species: "dog", toxin: "dark_chocolate", unit: "bar", weight_kg: 18, amount: 3, minutes_since_ingestion: 15 },
    });
    expect(buildCheck(form({ species: "cat", weight: "", amount: "", unit: "bar" }), toxin("lilies"))).toEqual({
      payload: { species: "cat", toxin: "lilies", unit: "leaf" },
    });
  });

  it.each([
    [{ weight: "" }, "Enter the weight"],
    [{ amount: "" }, "Enter the amount"],
    [{ weight: "0" }, "Weight must be between"],
    [{ weight: "500" }, "Weight must be between"],
    [{ amount: "-1" }, "Amount must be"],
    [{ minutes: "-3" }, "Minutes ago"],
    [{ weight: "abc" }, "Weight must be between"],
    [{ amount: "1,000" }, "without thousands separators"],
    [{ weight: "0x10" }, "Weight must be between"],
    [{ amount: "1e9" }, "Amount must be"],
  ])("asks for what is missing instead of calling the server: %o", (patch, hint) => {
    const out = buildCheck(form(patch), toxin("ibuprofen"));
    expect("hint" in out && out.hint).toContain(hint);
  });

  it("reads a decimal point or comma and never guesses a thousands separator", () => {
    expect(["4.2", "4,2", " 18 ", ".5", "0,999", "5."].map(readNumber)).toEqual([4.2, 4.2, 18, 0.5, 0.999, 5]);
    expect(["1,000", "12,500"].map(readNumber)).toEqual(["ambiguous", "ambiguous"]);
    expect(["1.000,5", "1 000", "Infinity", "NaN", "--1"].map(readNumber)).toEqual(Array(5).fill("invalid"));
    expect(readNumber("  ")).toBeUndefined();
  });

  it("summarises each species from the engine's bands", () => {
    const summary = (key: string, sp: "dog" | "cat") => speciesSummary(toxin(key).species[sp]);
    expect(summary("dark_chocolate", "dog")).toEqual({ urgency: "AMBER", text: "ER ≥40 mg/kg" });
    expect(summary("xylitol", "dog")).toEqual({ urgency: "RED", text: "ER ≥100 mg/kg" });
    expect(summary("acetaminophen", "cat")).toEqual({ urgency: "AMBER", text: "ER at any dose" });
    expect(summary("lilies", "cat")).toEqual({ urgency: "RED", text: "any exposure" });
    expect(summary("lilies", "dog")).toEqual({ urgency: "GREEN", text: "any exposure" });
    expect(summary("peace_lily", "cat")).toEqual({ urgency: "AMBER", text: "any exposure" });
  });
});

describe("toxin guide client", () => {
  const payload = { species: "dog" as const, toxin: "xylitol", unit: "g", weight_kg: 10, amount: 5 };

  it("posts the check as JSON and returns the result", async () => {
    let seen: [string, RequestInit] | undefined;
    const fake = (async (url: RequestInfo | URL, init?: RequestInit) => {
      seen = [String(url), init!];
      return new Response(JSON.stringify(checks.biscuit), { status: 200 });
    }) as typeof fetch;
    const out = await checkToxin(payload, undefined, fake);
    expect(out).toEqual({ ok: true, result: checks.biscuit });
    expect(seen![0]).toBe("/api/toxicology/check");
    expect(seen![1].method).toBe("POST");
    expect(JSON.parse(String(seen![1].body))).toEqual(payload);
  });

  it("shows the server's reason for a refusal and survives a dead server", async () => {
    const refused = { detail: [{ type: "value_error", loc: ["body", "unit"], msg: "unit for xylitol must be one of: piece" }] };
    expect(await checkToxin(payload, undefined, respond(422, refused))).toEqual({
      ok: false, error: "unit for xylitol must be one of: piece",
    });
    const dead = (async () => Promise.reject(new TypeError("offline"))) as typeof fetch;
    expect(await checkToxin(payload, undefined, dead)).toEqual({ ok: false, error: "Could not reach the Pawline server." });
    expect(errorText(500, null)).toBe("The check failed (500).");
    await expect(loadCatalog(undefined, respond(503, {}))).rejects.toThrow("catalog 503");
    expect((await loadCatalog(undefined, respond(200, catalog))).count).toBe(12);
  });
});

describe("toxin guide drawer", () => {
  it("shows urgency, mg/kg math, mechanism, emesis advice and a linked citation", () => {
    const out = html(createElement(GuideResult, { result: checks.biscuit }));
    expect(out).toContain("tg-red");
    for (const part of [">RED<", "Critical ER", "86.7 mg/kg", "4 squares × 390 mg = 1560 mg ÷ 18.00 kg", "adenosine",
      "Do not induce vomiting at home unless a veterinarian tells you to.", "Dose only", "theobromine only"])
      expect(out).toContain(part);
    expect(out).toContain('href="https://www.merckvetmanual.com/toxicology/food-hazards/chocolate-toxicosis-in-animals"');
    expect(out).toContain('rel="noopener noreferrer"');
  });

  it("shows a cat lily as red with no mg/kg", () => {
    const out = html(createElement(GuideResult, { result: checks.catLily }));
    expect(out).toContain("Any exposure");
    expect(out).toContain("Never try to make a cat vomit at home");
    expect(out).toContain("lovely-lilies-and-curious-cats");
    expect(out).not.toMatch(/\d mg\/kg/);
  });

  it("lists all twelve toxins with a dog and a cat column", () => {
    const out = html(createElement(GuideTable, { catalog, selected: "lilies", onPick: () => undefined }));
    expect(out.match(/<th scope="row">/g)).toHaveLength(12);
    expect(out).toContain('aria-pressed="true">True lily (Lilium/Hemerocallis)</button>');
    expect(out).toContain("Lily of the valley (Convallaria majalis)");
  });

  it("says which of the case's signs the dose check leaves out", () => {
    const note = (symptoms: string[]) =>
      html(createElement(CaseNote, { caseId: "PAW-4091", symptoms, onLoad: () => undefined }));
    expect(note(["tremors"])).toContain("Load the figures from case PAW-4091");
    expect(note(["tremors"])).toContain("<strong>tremors</strong>. Signs are not part of this check.");
    expect(note([])).not.toContain("Signs are not part");
  });

  it("renders nothing until opened, then loads the reference", () => {
    const props = { onClose: () => undefined, assessment: null, caseId: null };
    expect(html(createElement(ToxinGuide, { ...props, open: false }))).toBe("");
    const out = html(createElement(ToxinGuide, { ...props, open: true }));
    expect(out).toContain('aria-label="Toxin guide"');
    expect(out).toContain("Loading the reference");
  });

  it("is one click from the console header", () => {
    vi.stubGlobal("window", { location: { search: "", protocol: "http:", host: "pawline.test" } });
    vi.stubGlobal("localStorage", { getItem: () => null, setItem: () => undefined });
    const out = html(createElement(App));
    expect(out).toMatch(/<button[^>]*aria-expanded="false"[^>]*>Toxin Guide<\/button>/);
    expect(out).toContain("OS Voice: Off");
  });
});

import { afterEach, describe, expect, it, vi } from "vitest";
import fixture from "./replay.fixture.json";
import { buildSbar, type SbarBrief, type SbarInput } from "./sbar";
import { OWNER_WITHHELD, REDACTED, downloadSbar, escapeMarkdown, redact, sbarFilename, sbarMarkdown } from "./sbarExport";
import type { Snapshot } from "./types";

// `replay.fixture.json` is the engine's own output (tests/test_pawline.py keeps it current).
type State = Pick<Snapshot, "pet" | "assessment" | "case" | "revisions" | "recommendedClinic" | "handoff">;
const CASES = fixture as unknown as Record<"biscuit" | "mochi", Record<"rev1" | "rev2", State>>;

const input = (s: State): SbarInput => ({
  caseData: s.case, assessment: s.assessment, pet: s.pet, revisions: s.revisions, clinic: s.recommendedClinic, handoff: s.handoff,
});
const brief = (s: State): SbarBrief => buildSbar(input(s))!;
const AT = new Date("2027-01-02T23:30:00Z");
const headings = (md: string) => md.split("\n").filter((l) => /^\s*(?:[-*]\s+)?#{1,6}\s/.test(l));

const TWILIO_SID = (prefix: string) => `${prefix}${"0123456789abcdef".repeat(2)}`;
// Built at run time, so no credential-shaped literal sits in the repository.
const LLM_KEY = ["sk", "ant", "abcdefghij1234567890"].join("-");
const splitBy = (mark: string, text: string) => [...text].join(mark);

/** What the Export SBAR (.md) button saves: the text of the Blob handed to the browser. */
async function exported(b: SbarBrief): Promise<string> {
  let blob: Blob | undefined;
  vi.stubGlobal("document", { createElement: () => ({ click: vi.fn(), remove: vi.fn() }), body: { appendChild: vi.fn() } });
  vi.stubGlobal("URL", { createObjectURL: (x: Blob) => ((blob = x), "blob:sbar"), revokeObjectURL: vi.fn() });
  downloadSbar(b, AT);
  return blob!.text();
}

afterEach(() => vi.unstubAllGlobals());

describe("SBAR Markdown export", () => {
  const md = sbarMarkdown(brief(CASES.biscuit.rev2), AT);

  it("is deterministic for the same brief and time", () => {
    expect(sbarMarkdown(brief(CASES.biscuit.rev2), AT)).toBe(md);
    expect(md).toContain("Prepared 2027-01-02 23:30 UTC by Pawline.");
  });

  it("carries signalment, dose math, severity citation, emesis guardrail, timeline and ER bay ETA", () => {
    expect(md.startsWith("# Vet ER SBAR handoff · PAW-4091 Rev 2 · Critical ER (P1)\n")).toBe(true);
    for (const line of [
      "- **Acuity:** RED · Critical ER · P1",
      "- **Destination:** DEMO directory · Lake Union 24/7 Pet ER, 1420 Fairview Ave N · simulated bay LKU-R1 (P1)",
      "- **Name:** Biscuit",
      "- **Signalment:** Dog · Golden Retriever · Male · 11 months",
      "- **Weight:** 18.0 kg (39.7 lb)",
      "- **Never induce emesis without DVM sign-off.**",
      "- Dose: 4 squares × 390 mg = 1560 mg ÷ 18.00 kg = 86.7 mg/kg theobromine",
    ]) expect(md).toContain(line);
    expect(md).toMatch(/- \*\*ETA:\*\* ETA \\~\d+ min · Demo · \d\.\d mi at 25 mph est\./);
    expect(md).toContain("Merck Veterinary Manual, chocolate toxicosis.");
    for (const h of ["## S · Situation", "## B · Background", "## A · Assessment", "## R · Recommendation", "## Timeline"])
      expect(md).toContain(h);
    const timeline = md.split("## Timeline\n\n")[1].split("\n\n")[0].split("\n");
    expect(timeline).toHaveLength(3);
    expect(timeline[0]).toMatch(/^- Estimated exposure: \d{4}-\d\d-\d\d \d\d:\d\d UTC \(from the caller's report\)$/);
    expect(timeline[1]).toMatch(/^- \d{4}-\d\d-\d\d \d\d:\d\d UTC · Rev 1 · 3 bars .*57\.0 mg\/kg .*bay LKU-B\d · First report$/);
    expect(timeline[2]).toContain("Rev 2 · 4 squares");
  });

  it("counts the exposure time back from the latest revision", () => {
    const state = CASES.biscuit.rev2;
    const last = state.revisions.at(-1)!;
    expect(brief(state).exposureAt).toBe(last.at - last.data.minutesSinceIngestion! * 60);
    const unknown = { ...state, revisions: [{ ...last, data: { ...last.data, minutesSinceIngestion: null } }] };
    expect(brief(unknown).exposureAt).toBeNull();
    expect(sbarMarkdown(brief(unknown), AT)).not.toContain("Estimated exposure");
  });

  it("states the feline lily contraindication with its FDA source", () => {
    const lily = sbarMarkdown(brief(CASES.mochi.rev2), AT);
    expect(lily).toContain("no safe dose of any true lily in a cat");
    expect(lily).toContain("U.S. FDA: Lovely Lilies and Curious Cats");
    expect(lily).not.toContain("mg/kg");
  });

  it("withholds the owner's name", () => {
    expect(md).toContain(`- ${OWNER_WITHHELD} · verified clinic record (PIN) · 11 months`);
    expect(md).not.toMatch(/Maya|Chen/);
    expect(sbarMarkdown(brief(CASES.mochi.rev2), AT)).not.toMatch(/Carlos|Mendez/);
  });

  it("strips phone numbers and tokens wherever they turn up", () => {
    const secrets = [
      "+12065550199", "+1 (206) 555-0142", "+44 20 7946 0958", "(206) 555-0143", "206.555.0144", "2065550145",
      "555-0146", TWILIO_SID("AC"), TWILIO_SID("CA"), TWILIO_SID("SK"), ["sk", "proj", "abcdefghijklmnop1234"].join("-"),
      "eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiJ4In0.c2lnbmF0dXJl", "Bearer abcdef123456.ghij", `SIM-${"ab12".repeat(8)}`,
    ];
    const s = CASES.biscuit.rev2;
    const dirty: State = {
      ...s,
      pet: { ...s.pet!, age: `age ${secrets[0]}` },
      case: {
        ...s.case!, allergies: secrets.join(" ; "), symptoms: `call ${secrets[1]}`, amount: `4 squares ${secrets[2]}`,
        erClinicName: `ER ${secrets[3]}`, breed: `${secrets[6]} ${secrets[8]}`,
      },
      handoff: { ...s.handoff!, vetLine: secrets[9] },
    };
    const out = sbarMarkdown(brief(dirty), AT);
    for (const secret of secrets) expect(out).not.toContain(secret);
    expect(out).not.toMatch(/555[-.\\ ]?01|206\D{0,3}555|0123456789abcdef|abcdefghijklmnop|eyJ|ab12ab12/);
    expect(out).toContain(REDACTED.replace("[", "\\[").replace("]", "\\]"));
  });

  it.each([
    ["zero-width split", "+1206\u200b555\u200b0199"],
    ["non-breaking hyphens", "206\u2011555\u20110199"],
    ["en dashes", "206\u2013555\u20130199"],
    ["fullwidth digits", "\uff12\uff10\uff16-\uff15\uff15\uff15-\uff10\uff11\uff19\uff19"],
    ["newline split", "206-555\n0199"],
    ["a PIN read aloud", "PIN is 2 4 0 9"],
  ])("redacts through %s", (_, value) => {
    const out = redact(`call ${value} now`);
    expect(out).toContain(REDACTED);
    expect(out.replace(/\D/g, "")).toBe("");
  });

  it.each([
    ["zero-width space", "\u200b"],
    ["zero-width joiner", "\u200d"],
    ["word joiner", "\u2060"],
    ["byte-order mark", "\ufeff"],
    ["soft hyphen", "\u00ad"],
    ["grapheme joiner", "\u034f"],
    ["bidi embedding", "\u202a"],
    ["variation selector", "\ufe0f"],
    ["Hangul filler", "\u3164"],
    ["tag character", "\u{e0020}"],
    ["control character", "\u0001"],
  ])("masks a phone number and keys split by a %s", (_, mark) => {
    const secrets = ["+12065550199", TWILIO_SID("AC"), TWILIO_SID("SK"), LLM_KEY];
    expect(redact(secrets.map((s) => splitBy(mark, s)).join(" / "))).toBe(secrets.map(() => REDACTED).join(" / "));
  });

  it.each([
    "Call\u200b206-555-0199", // an invisible word break in front of the number
    "\u202a+1 206 555 0199\u202cnow", // bidi marks around it, as phone apps paste numbers
    "Call\u200b206\u00ad555\u00ad0199", // split and glued at once
    "Call\u200b555\u200b-0199", // local 7-digit form
    "4091\u200b206\u200b555\u200b0199",
    `token\u200b${splitBy("\u200b", TWILIO_SID("AC"))}\u200bend`,
    `key\u200b${splitBy("\u00ad", LLM_KEY)}`,
    "PIN\u200b2\u200b4\u200b0\u200b9",
  ])("masks a secret that removing the character would glue to its neighbour: %j", (value) => {
    const out = redact(value);
    expect(out).toContain(REDACTED);
    expect(out).not.toMatch(/206|555|0199|2409|0123456789|abcdefghij/);
  });

  it.each([
    "¿Cuántos gramos? Mi gata lamió el agua del jarrón hace 30 minutos; ¡el niño se preocupó!",
    "Señora Muñoz: 1º informe, ½ barra de chocolate… 86.7 mg/kg · Rev 1 → Rev 2",
  ])("keeps Spanish text intact: %s", (text) => {
    expect(redact(text)).toBe(text);
    expect(redact(text.normalize("NFD"))).toBe(text);
    // A hidden character costs only itself.
    expect(redact(text.replaceAll(" ", " \u200b"))).toBe(text);
  });

  it("does not read a breed or a drug as a PIN when hidden characters drop the guards", () => {
    for (const dose of ["Miniature Pinscher\u200b 1026 mg", "codeine\u00ad 1000 mg"])
      expect(redact(dose)).not.toContain(REDACTED);
    expect(redact("PIN\u200b2409")).toBe(`PIN${REDACTED}`);
  });

  it("saves no phone number or token that a record splits with invisible characters", async () => {
    const s = CASES.biscuit.rev2;
    const sid = "AC" + "\u200b" + TWILIO_SID("AC").slice(2);
    const keySid = "SK" + "\u00ad" + TWILIO_SID("SK").slice(2);
    const llmKey = "sk-" + "\ufeff" + LLM_KEY.slice(3);
    const dirty: State = {
      ...s,
      pet: { ...s.pet!, age: "11 meses, llame al +1\u200b206\u200b555\u200b0199" },
      case: {
        ...s.case!,
        owner: "José Núñez",
        allergies: `sulfonamidas (alergia crónica) ${sid} ${keySid}`,
        symptoms: `temblores, Tel\u200b206\u00ad555\u00ad0142`,
        erClinicName: `Clínica Muñoz ${llmKey}`,
      },
    };
    const out = await exported(brief(dirty));
    expect(out).not.toMatch(/[\u00ad\u200b\ufeff]/);
    expect(out).not.toMatch(/206\D{0,3}555|555\D{0,3}01|0123456789abcdef|abcdefghij|José|Núñez/);
    expect(out).toContain("sulfonamidas (alergia crónica) \\[redacted\\] \\[redacted\\]");
    expect(out).toContain("Clínica Muñoz \\[redacted\\]");
    expect(out).toContain("11 meses, llame al \\[redacted\\]");
    expect(out).toContain(OWNER_WITHHELD);
  });

  it("leaves clinical numbers alone", () => {
    for (const line of [
      "4 squares × 390 mg = 1560 mg ÷ 18.00 kg = 86.7 mg/kg theobromine",
      "Rev 1 → Rev 2: 57.0 mg/kg → 86.7 mg/kg (+29.7) · Urgent ER → Critical ER · P2 → P1",
      "GI 100–125, renal 175–300, CNS >400 mg/kg",
      "PAW-4091 · bay LKU-R1 · 1420 Fairview Ave N · 8.2 mi at 25 mph est.",
      "IV fluid diuresis at 2–3× maintenance for 48–72 hours.",
      "0.22–1.0 g per piece; 1026 mg; 2026-12-29",
      "verified clinic record (PIN) · 11 months",
    ]) expect(redact(line)).toBe(line);
  });

  it("neutralises Markdown injected through names and records", () => {
    const attack = [
      "[open](javascript:alert(1))", "![pixel](http://evil.example/p.png)", "<img src=x onerror=alert(1)>", "<!channel>",
      "@everyone", "`rm -rf`", "**bold**", "| a | b |", "\n\n# Injected heading\n- [ ] task", "www.evil.example",
      "&lt;script&gt;",
    ].join(" ");
    const s = CASES.biscuit.rev2;
    const dirty: State = {
      ...s,
      pet: { ...s.pet!, name: attack, breed: "# Not a heading", sex: "1. first" },
      case: { ...s.case!, petName: attack, allergies: attack, erClinicName: attack },
    };
    const out = sbarMarkdown(brief(dirty), AT);
    expect(headings(out)).toEqual(headings(md));
    expect(out.split("\n").filter((l) => l.startsWith("#"))).toHaveLength(md.split("\n").filter((l) => l.startsWith("#")).length);
    expect(out).not.toMatch(/(?<!\\)\]\(|(?<!\\)<|(?<!\\)`|(?<!\\)\||(?<!\\)\*\*bold/);
    expect(out).not.toMatch(/http:\/\/|www\.evil|@everyone|(?<!\\)<!channel/);
    expect(out).not.toMatch(/^- \[ \]/m);
    expect(out).toContain("http\\[:\\]//evil.example/p.png");
  });

  it("escapes a value that would open a block of its own", () => {
    expect(escapeMarkdown("# heading")).toBe("\\# heading");
    expect(escapeMarkdown("- item")).toBe("\\- item");
    expect(escapeMarkdown("2) item")).toBe("2\\) item");
    expect(escapeMarkdown("18.0 kg")).toBe("18.0 kg");
    expect(escapeMarkdown("a\r\n\u2028> quote")).toBe("a \\> quote");
    expect(escapeMarkdown("\u202eevil")).toBe("evil");
  });

  it("names the file after the case, safely", () => {
    expect(sbarFilename("PAW-4091")).toBe("pawline-sbar-PAW-4091.md");
    expect(sbarFilename("../../etc/passwd")).toBe("pawline-sbar-_etc_passwd.md");
    expect(sbarFilename("")).toBe("pawline-sbar-case.md");
  });

  it("downloads the Markdown under that name", async () => {
    const anchor = { href: "", download: "", click: vi.fn(), remove: vi.fn() };
    let blob: Blob | undefined;
    const revoke = vi.fn();
    vi.stubGlobal("document", { createElement: () => anchor, body: { appendChild: vi.fn() } });
    vi.stubGlobal("URL", { createObjectURL: (b: Blob) => ((blob = b), "blob:sbar"), revokeObjectURL: revoke });
    expect(downloadSbar(brief(CASES.biscuit.rev2), AT)).toBe("pawline-sbar-PAW-4091.md");
    expect([anchor.href, anchor.download]).toEqual(["blob:sbar", "pawline-sbar-PAW-4091.md"]);
    expect(anchor.click).toHaveBeenCalledOnce();
    expect(revoke).toHaveBeenCalledWith("blob:sbar");
    expect(blob!.type).toBe("text/markdown;charset=utf-8");
    expect(await blob!.text()).toBe(md);
  });
});

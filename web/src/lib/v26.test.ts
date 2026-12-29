/** v2.6: press-1 transfer states, Watch Live Calls, honest clinic directory and PII-free exports. */
import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { afterEach, describe, expect, it, vi } from "vitest";
import { ClinicalHero, LISTENING_TITLE, emesisCallout, redFlagSummary } from "../components/ClinicalHero";
import { ErBayMap } from "../components/ErBayMap";
import { SmsHandoff } from "../components/SmsHandoff";
import { TransferBar } from "../components/TransferBar";
import { LISTENING_NOTE, VoiceLine, WATCH_LABEL } from "../components/VoiceLine";
import { auditFilenameFromHeader, downloadAuditLog } from "./auditExport";
import { OWNER_WITHHELD, REDACTED, redact, scrubExport } from "./redact";
import fixture from "./replay.fixture.json";
import { buildSbar, formatSbarText, type SbarInput } from "./sbar";
import { sbarMarkdown } from "./sbarExport";
import { EMPTY_PIN, normalizeSnapshot } from "./snapshot";
import { lineDot, lineText, playVet, transferLabel, transferPhase, vetControls } from "./transfer";
import type { CaseData, Clinic, Handoff, RedFlag, Snapshot } from "./types";
import { PSTN_FEED, isPhoneCall, watchStatus } from "./watch";

type State = Pick<Snapshot, "pet" | "assessment" | "case" | "revisions" | "recommendedClinic" | "handoff">;
const CASES = fixture as unknown as Record<"biscuit" | "mochi", Record<"rev1" | "rev2", State>>;
const REV2 = CASES.biscuit.rev2;
const input = (s: State): SbarInput => ({
  caseData: s.case, assessment: s.assessment, pet: s.pet, revisions: s.revisions, clinic: s.recommendedClinic, handoff: s.handoff,
});
const html = (el: Parameters<typeof renderToStaticMarkup>[0]) => renderToStaticMarkup(el);
const noop = () => undefined;
// Built at run time, so no credential-shaped literal sits in the repository.
const CALL_SID = "CA" + "0123456789abcdef".repeat(2);
const HANDOFF = { ...REV2.handoff!, status: "bridging", revision: 2 } as Handoff;
const withStatus = (status: string): Handoff => ({ ...HANDOFF, status });

describe("press-1 transfer states", () => {
  it("labels each stage the way the console shows it", () => {
    expect(transferLabel(HANDOFF)).toBe("Bridging (Whispering Rev 2 to Vet)");
    expect(transferLabel(withStatus("whispering"))).toBe("Bridging (Whispering Rev 2 to Vet)");
    expect(transferLabel(withStatus("vet_accepted"))).toBe("Vet Pressed 1 · Bridging to Owner");
    expect(transferLabel(withStatus("completed"))).toContain("Transfer completed");
    expect(transferLabel(withStatus("no_answer"))).toBe("No answer from the vet · owner sent to nearest ER");
    expect(transferLabel({ status: "bridging", revision: null })).toBe("Bridging (Whispering red flag to Vet)");
    expect(lineText(HANDOFF)).toBe("Bridging to ER vet");
    expect(["bridging", "vet_accepted", "connected", "completed", "no_answer"].map((status) => lineDot({ status }))).toEqual([
      "connecting", "connecting", "live", "ended", "handoff",
    ]);
    expect(lineText(withStatus("vet_accepted"))).toBe("Vet accepted · bridging");
    expect(transferPhase("vet_accepted")).toBe("accepted");
    expect(transferPhase("completed")).toBe("connected");
    expect(transferPhase("vet_declined")).toBe("failed");
  });

  it("offers vet buttons on simulator calls only, never on a phone call", () => {
    expect(vetControls("sim", HANDOFF).map((c) => c.label)).toEqual(["Vet presses 1", "Vet declines", "No answer"]);
    expect(vetControls("sim", withStatus("vet_accepted")).map((c) => c.action)).toEqual(["hangup"]);
    expect(vetControls("sim", withStatus("completed"))).toEqual([]);
    expect(vetControls("twilio", HANDOFF)).toEqual([]);
    const bar = (mode: string, status = "bridging") => html(createElement(TransferBar, { handoff: withStatus(status), mode, onVet: noop }));
    expect(bar("sim")).toContain("Bridging (Whispering Rev 2 to Vet)");
    expect(bar("sim")).toContain("Vet presses 1");
    expect(bar("twilio")).not.toContain("<button");
    expect(bar("twilio", "vet_accepted")).toContain("Vet Pressed 1 · Bridging to Owner");
    expect(html(createElement(TransferBar, { handoff: null, mode: "sim", onVet: noop }))).toBe("");
  });

  it("the handoff tab walks the whisper, press-1 flow and timeline", () => {
    const tab = (status: string, mode = "sim") =>
      html(createElement(SmsHandoff, {
        sms: [], mode, onVet: noop,
        handoff: { ...withStatus(status), events: [{ status: "bridging", at: 1 }, { status, at: 2 }], acceptedRevision: 2, revisionMatched: true },
      }));
    const ringing = tab("bridging");
    expect(ringing).toContain("Vet presses 1");
    expect(ringing).not.toContain("Accepted Rev");
    const accepted = tab("vet_accepted");
    expect(accepted).toContain("Accepted Rev 2 · matches the case on screen");
    expect(accepted).toContain("End transfer");
    expect(accepted).toContain("Pressed 1");
    expect(tab("no_answer")).toContain("ASPCA Poison Control");
    expect(tab("bridging", "twilio")).not.toContain("Vet presses 1");
  });

  it("leads the handoff tab with the whisper the vet hears", () => {
    const out = html(createElement(SmsHandoff, { sms: [], handoff: HANDOFF, mode: "sim", onVet: noop }));
    expect(out.indexOf("Spoken to the vet before bridging")).toBeLessThan(out.indexOf("&lt;Connect"));
    expect(out).toContain("No care card yet");
  });

  it("plays the vet through the server, not in the browser", async () => {
    let seen = { url: "", body: "" };
    const fake = (async (url: RequestInfo | URL, init?: RequestInit) => {
      seen = { url: String(url), body: String(init?.body) };
      return new Response("{}", { status: 200 });
    }) as typeof fetch;
    expect(await playVet("SIM-DEMO-abc", "accept", fake)).toBe(true);
    expect(seen).toEqual({ url: "/api/sessions/SIM-DEMO-abc/sim-vet", body: '{"action":"accept"}' });
  });
});

describe("Watch Live Calls", () => {
  it("follows only phone calls on a phone-only feed", () => {
    expect(PSTN_FEED).toBe("pstn");
    expect(isPhoneCall({ mode: "twilio", sessionId: CALL_SID })).toBe(true);
    expect(isPhoneCall({ mode: "sim", sessionId: "SIM-abc" })).toBe(false);
    expect(isPhoneCall({ mode: "twilio", sessionId: "SIM-abc" })).toBe(false);
    expect(isPhoneCall(null)).toBe(false);
    expect([watchStatus(null), watchStatus({ status: "active" }), watchStatus({ status: "ended" })]).toEqual([
      "Watching live PSTN", "Live PSTN call", "Phone call ended · still watching",
    ]);
  });

  it("is a toggle beside Answer Line (Demo) and Via Twilio, listening until a call arrives", () => {
    const base = {
      via: null, elapsed: 0, progress: { text: "", spokenChars: 0, ratio: 0, speaking: false }, micActive: false, tick: 0,
      pin: EMPTY_PIN, pinEcho: "", language: "en-US", notice: null, onAnswer: noop, onHangup: noop, onTwilio: noop,
      onTalkStart: noop, onTalkEnd: noop, onBargeIn: noop, onKey: noop, onWatch: noop,
    };
    const idle = html(createElement(VoiceLine, { ...base, line: "idle" }));
    for (const label of ["Answer Line (Demo)", "Via Twilio", WATCH_LABEL]) expect(idle).toContain(label);
    expect(idle).toContain('aria-pressed="false"');
    expect(idle).not.toContain(LISTENING_NOTE);
    const watching = html(createElement(VoiceLine, { ...base, line: "watching", watching: true, listening: true }));
    expect(watching).toContain(LISTENING_NOTE);
    expect(watching).toContain("Stop Watching");
    expect(watching).toContain('aria-pressed="true"');
    expect(watching).not.toContain('class="key"'); // the phone caller has their own keypad
    expect(watching).not.toContain("Hold to Talk");
    const followed = html(createElement(VoiceLine, { ...base, line: "watching", watching: true, listening: false }));
    expect(followed).not.toContain(LISTENING_NOTE); // a call is on screen
    expect(followed).toContain("simulator calls are hidden");
    const onCall = html(createElement(VoiceLine, { ...base, line: "live" }));
    expect(onCall).not.toContain(WATCH_LABEL); // one click must not drop a live call
    expect(html(createElement(ClinicalHero, { assessment: null, caseData: null, pet: null, listening: true }))).toContain(LISTENING_TITLE);
  });
});

describe("red flag before any dose", () => {
  const flag: RedFlag = {
    signs: ["seizure"], species: "dog", weightKg: null, toxin: "dark_chocolate", toxinName: "70% dark chocolate", petName: null, at: 0,
  };

  it("shows a critical transfer, not an idle console", () => {
    const out = html(createElement(ClinicalHero, { assessment: null, caseData: null, pet: null, redFlag: flag }));
    expect(out).toContain("Your dog needs a vet now");
    expect(out).toContain("P1 · Red-flag transfer");
    expect(out).toContain("tone-critical");
    expect(redFlagSummary(flag)).toEqual(["Red flag: seizure", "70% dark chocolate reported", "Transferred without waiting for weight or amount"]);
  });

  it("survives snapshot parsing, and a phone call defaults to no directory", () => {
    const s = normalizeSnapshot({ sessionId: CALL_SID, mode: "twilio", redFlag: flag });
    expect(s?.redFlag?.signs).toEqual(["seizure"]);
    expect(s?.directory).toBe("none");
    expect(normalizeSnapshot({ sessionId: "SIM-1" })?.directory).toBe("demo");
  });
});

it("an unknown ingestion time never reads as a question mark", () => {
  const a = { ...CASES.biscuit.rev1.assessment!, emesis: { ...CASES.biscuit.rev1.assessment!.emesis, contraindications: [], vetMayConsider: true, windowRemainingMin: null } };
  expect(emesisCallout(a)?.text).toBe("Emesis vet-directed only · time eaten unknown");
});

describe("honest clinic directory", () => {
  const demo: Clinic = {
    id: "lakeunion", name: "Lake Union 24/7 Pet ER", address: "1420 Fairview Ave N", phone: "+1 206 555 0141", distance_mi: 3.1,
    wait_min: 8, oxygen: true, dialysis: false, map_x: 0.68, map_y: 0.3, bay_prefix: "LKU", recommended: true,
  };
  const phoneCase = { ...REV2.case!, erDirectory: "none", erClinicId: "none", erClinicName: "Nearest 24-hour emergency vet", erClinicAddress: "", erBayCode: "" } as CaseData;

  it("never shows a demo clinic or bay for a phone caller with no verified clinic", () => {
    const out = html(createElement(ErBayMap, { clinics: [demo], caseData: phoneCase, directory: "none" }));
    expect(out).toContain("nearest 24-hour emergency animal hospital");
    expect(out).toContain("888-426-4435");
    expect(out).not.toMatch(/Lake Union|Fairview|LKU|wait/);
    const brief = buildSbar({ ...input(REV2), caseData: phoneCase, clinic: null, handoff: null })!;
    expect(brief.arrival.destination).toBe("Nearest 24-hour emergency vet (P1) · no clinic reserved");
    expect(brief.arrival.eta).toBe("ETA unknown");
    expect(brief.arrival.transfer).toBe("Owner directed to the nearest 24-hour ER and ASPCA Poison Control");
  });

  it("lists a configured clinic without a made-up map, distance or bay", () => {
    const real: Clinic = { ...demo, id: "verified-0", name: "Ballard Animal Emergency", address: "900 Market Street", distance_mi: null, wait_min: null, map_x: null, map_y: null };
    const c = { ...phoneCase, erDirectory: "verified", erClinicId: "verified-0", erClinicName: real.name, erClinicAddress: real.address } as CaseData;
    const out = html(createElement(ErBayMap, { clinics: [real], caseData: c, directory: "verified" }));
    expect(out).toContain("Ballard Animal Emergency");
    expect(out).toContain("No bay reserved");
    expect(out).not.toMatch(/data-testid="pin"|<svg viewBox="0 0 480|min wait|Sim\. bay/);
    expect(buildSbar({ ...input(REV2), caseData: c, clinic: real, handoff: null })!.arrival.destination).toBe(
      "Ballard Animal Emergency, 900 Market Street (P1) · no bay reserved, call ahead",
    );
  });

  it("says it is waiting, not routing, before a watched call", () => {
    const out = html(createElement(ErBayMap, { clinics: [demo], caseData: null, directory: "listening" }));
    expect(out).toContain("Waiting for a phone call");
    expect(out).not.toContain("Lake Union");
  });

  it("the SBAR says where the transfer really stands", () => {
    const transfer = (status: string) => buildSbar({ ...input(REV2), handoff: withStatus(status) })!.arrival.transfer;
    expect(transfer("bridging")).toContain("whisper briefing plays before the owner is bridged");
    expect(transfer("vet_accepted")).toContain("pressed 1 and accepted");
    expect(transfer("busy")).toContain("not connected");
  });
});

describe("exports carry no owner name and no CallSid", () => {
  afterEach(() => vi.unstubAllGlobals());

  const dirty: State = {
    ...REV2,
    case: { ...REV2.case!, symptoms: `shaking; Maya said call sid ${CALL_SID}`, allergies: "ask Mr. Chen (maya.chen@example.com)" },
    pet: { ...REV2.pet!, age: "11 months, lives at 12 oak street" },
  };

  it.each([
    ["Markdown export", () => sbarMarkdown(buildSbar(input(dirty))!)],
    ["clipboard brief", () => formatSbarText(buildSbar(input(dirty))!)],
  ])("%s", (_, build) => {
    const out = build();
    expect(out).not.toMatch(/Maya|Chen|maya\.chen|oak street/i);
    expect(out).not.toContain(CALL_SID.slice(2));
    expect(out).toContain("1420 Fairview Ave N"); // the clinic is the destination, not personal data
  });

  it("the printed sheet's background line withholds the owner", () => {
    const brief = buildSbar(input(REV2))!;
    expect(brief.sections.find((s) => s.key === "B")!.lines[0]).toContain(OWNER_WITHHELD);
    expect(JSON.stringify(brief.sections)).not.toMatch(/Maya|Chen/);
  });

  it("the downloaded audit JSON, even if a server let something through", async () => {
    const leaky = JSON.stringify({
      session: { sessionId: CALL_SID },
      transcript: [{ text: "Thanks, Maya. I have Biscuit." }, { text: "MAYA CHEN, CA sid " + CALL_SID }],
      caseRevisions: [{ data: { owner: "Maya Chen" } }],
    });
    let saved: Blob | null = null;
    const anchor = { click: noop, remove: noop, href: "", download: "" };
    vi.stubGlobal("document", { createElement: () => anchor, body: { appendChild: noop } });
    vi.stubGlobal("URL", { createObjectURL: (b: Blob) => ((saved = b), "blob:x"), revokeObjectURL: noop });
    const res = await downloadAuditLog("live", "", (async () => new Response(leaky)) as typeof fetch, ["Maya Chen", null]);
    expect(res.ok).toBe(true);
    const text = await saved!.text();
    expect(text).not.toMatch(/Maya|MAYA|Chen|CHEN/);
    expect(text).not.toContain(CALL_SID);
    expect(JSON.parse(text).caseRevisions[0].data.owner).toBe(REDACTED);
    expect(scrubExport(`{"a":"Biscuit"}`, ["Maya Chen"])).toBe(`{"a":"Biscuit"}`);
  });

  it("never names a download after a CallSid", () => {
    const name = auditFilenameFromHeader(null, CALL_SID);
    expect(name).not.toContain(CALL_SID.slice(2, 12));
    expect(name).toMatch(/^pawline-audit-_redacted_\.json$/);
  });

  it("redacts emails and addresses but not clinical figures or clinic addresses", () => {
    expect(redact("write maya@example.com, 4412 Stone Way N, Seattle WA 98103")).not.toMatch(/maya|4412|98103/);
    for (const clinical of ["2 on the way", "about 7 minute drive", "1420 Fairview Ave N", "3 bars × 342 mg = 1026 mg"])
      expect(redact(clinical)).toBe(clinical);
  });
});

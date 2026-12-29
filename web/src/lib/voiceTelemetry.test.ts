import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it } from "vitest";
import { PrintSheet } from "../components/SbarCard";
import { VoiceTelemetryStrip } from "../components/VoiceTelemetryStrip";
import fixture from "./replay.fixture.json";
import { buildSbar, formatSbarText } from "./sbar";
import { sbarMarkdown } from "./sbarExport";
import { normalizeSnapshot } from "./snapshot";
import type { Snapshot, VoiceTelemetry } from "./types";

const telemetry: VoiceTelemetry = {
  scope: "relay",
  turns: [{
    kind: "speech", agentEntryId: 3, firstTokenMs: 12, speechEndToFirstTokenMs: 12,
    toolExecMs: 4, toolSpans: [{ offsetMs: 3, durationMs: 4 }], totalTurnMs: 20,
  }],
  bargeIns: [{ agentEntryId: 3, bargeInCutoverMs: 0.025, rolledBackChars: 42 }],
  heardOnlyRollbackCount: 1,
  summary: {
    speechEndToFirstTokenMs: { count: 2, p50: 12, p95: 18 },
    toolExecMs: { count: 2, p50: 4, p95: 8 },
    totalTurnMs: { count: 2, p50: 20, p95: 21 },
    bargeInCutoverMs: { count: 1, p50: 0.025, p95: 0.025 },
  },
};

describe("voice latency telemetry", () => {
  it("shows real durations with tool offsets on the turn scale", () => {
    const snap = normalizeSnapshot({ sessionId: "SIM-voice", voiceTelemetry: telemetry });
    const markup = renderToStaticMarkup(createElement(VoiceTelemetryStrip, { telemetry: snap?.voiceTelemetry }));
    expect(markup).toContain("Voice Latency &amp; Barge-In Telemetry");
    expect(markup).toContain("Latest speech turn · relay timing");
    expect(markup).toContain("<dt>TTFT</dt><dd>12<small> ms</small>");
    expect(markup).toContain("<dt>Barge-In Cutover</dt><dd>0.025<small> ms</small>");
    expect(markup).toContain('style="left:15%;width:20%"');
    expect(markup).toContain("<strong>1</strong><span>Heard-only rollbacks</span>");
  });

  it("renders placeholders when an older snapshot carries no telemetry", () => {
    const snap = normalizeSnapshot({ sessionId: "SIM-old" });
    const markup = renderToStaticMarkup(createElement(VoiceTelemetryStrip, { telemetry: snap?.voiceTelemetry }));
    expect(markup).toContain("Awaiting relay frames");
    expect(markup.match(/<dd>—/g)).toHaveLength(4);
    expect(markup).not.toContain(" ms</small>");
  });

  it("puts the same p50 and p95 readings in the print, Markdown and clipboard footers", () => {
    const s = fixture.biscuit.rev2 as unknown as Snapshot;
    const brief = buildSbar({
      caseData: s.case, assessment: s.assessment, pet: s.pet, revisions: s.revisions,
      clinic: s.recommendedClinic, handoff: s.handoff, voiceTelemetry: telemetry,
    })!;
    const values = "TTFT 12 / 18 · Tool 4 / 8 · Turn 20 / 21 · Barge-In Cutover 0.025 / 0.025";
    const print = renderToStaticMarkup(createElement(PrintSheet, { brief }));
    expect(print).toContain(`<div class="ip-voice-latency">Voice latency (relay p50 / p95, ms) · ${values}</div>`);
    expect(sbarMarkdown(brief)).toContain(values);
    expect(formatSbarText(brief)).toContain(values);
  });
});

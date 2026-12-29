import type { VoiceMetric, VoiceTelemetry } from "./types";

export const VOICE_METRICS: { key: VoiceMetric; label: string }[] = [
  { key: "speechEndToFirstTokenMs", label: "TTFT" },
  { key: "toolExecMs", label: "Tool" },
  { key: "totalTurnMs", label: "Turn" },
  { key: "bargeInCutoverMs", label: "Barge-In Cutover" },
];

export function latencyMs(value?: number | null): string {
  return typeof value === "number" && Number.isFinite(value) && value >= 0 ? String(value) : "—";
}

export function voiceLatencyFooter(summary?: VoiceTelemetry["summary"]): string | undefined {
  if (!VOICE_METRICS.some(({ key }) => summary?.[key]?.count)) return;
  const values = VOICE_METRICS.map(({ key, label }) => {
    const sample = summary?.[key];
    return `${label} ${latencyMs(sample?.p50)} / ${latencyMs(sample?.p95)}`;
  });
  return `Voice latency (relay p50 / p95, ms) · ${values.join(" · ")}`;
}

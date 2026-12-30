import { latencyMs, VOICE_METRICS } from "../lib/voiceTelemetry";
import type { VoiceTelemetry, VoiceTurn } from "../lib/types";

const TURN_LABEL: Record<VoiceTurn["kind"], string> = {
  greeting: "Greeting",
  speech: "Latest speech turn",
  dtmf: "PIN response",
  transferTimeout: "Transfer after silence",
};

export function VoiceTelemetryStrip({ telemetry }: { telemetry?: VoiceTelemetry | null }) {
  const turns = telemetry?.turns ?? [];
  const turn = turns.filter((sample) => sample.kind === "speech").at(-1) ?? turns.at(-1);
  const cutover = telemetry?.bargeIns?.at(-1)?.bargeInCutoverMs;
  const checkIns = telemetry?.silenceRepromptCount ?? 0;
  const total = turn?.totalTurnMs;
  const scale = Math.max(total ?? 0, cutover ?? 0, 0.001);
  const values = { ...turn, bargeInCutoverMs: cutover };

  return (
    <section className="voice-telemetry" aria-labelledby="voice-telemetry-heading">
      <div className="voice-telemetry-heading">
        <h2 id="voice-telemetry-heading">Voice Latency &amp; Barge-In Telemetry</h2>
        <span>{turn ? `${TURN_LABEL[turn.kind]} · relay timing` : "Awaiting relay frames"}</span>
      </div>
      <dl className="voice-telemetry-metrics">
        {VOICE_METRICS.map(({ key, label }) => {
          const reading = latencyMs(values[key]);
          const spans = key === "toolExecMs" ? turn?.toolSpans ?? [] : [{ offsetMs: 0, durationMs: values[key] ?? 0 }];
          return (
            <div className="voice-telemetry-metric" key={key} data-metric={key}>
              <dt>{label}</dt>
              <dd>
                {reading}{reading !== "—" && <small> ms</small>}
                <span className="voice-telemetry-track" aria-hidden="true">
                  {spans.filter((span) => span.durationMs > 0).map(({ offsetMs, durationMs }, i) => (
                    <span key={i} style={{ left: `${100 * offsetMs / scale}%`, width: `${100 * durationMs / scale}%` }} />
                  ))}
                </span>
              </dd>
            </div>
          );
        })}
      </dl>
      <div className="voice-telemetry-rollback">
        <strong>{telemetry?.heardOnlyRollbackCount ?? 0}</strong>
        <span>
          Heard-only rollbacks
          {(telemetry?.errorRecoveryCount ?? 0) > 0 && ` · ${telemetry?.errorRecoveryCount} error ${telemetry?.errorRecoveryCount === 1 ? "recovery" : "recoveries"}`}
          {checkIns > 0 && ` · ${checkIns} check-in${checkIns === 1 ? "" : "s"}`}
        </span>
      </div>
    </section>
  );
}

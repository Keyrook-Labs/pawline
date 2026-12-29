import type { JourneyStep } from "../lib/journey";
import { CheckIcon } from "./VoiceLine";

interface Props {
  steps: JourneyStep[];
  /** Opens the ER intake sheet from step 4; omit until there is a brief. */
  onOpenSheet?: () => void;
}

export function JourneyBar({ steps, onOpenSheet }: Props) {
  return (
    <nav className="journey" aria-label="Clinical triage journey">
      <ol>
        {steps.map((s) => {
          const body = (
            <>
              <span className="step-n" aria-hidden>
                {s.state === "done" ? <CheckIcon /> : s.state === "failed" ? "!" : s.n}
              </span>
              <span className="step-label">{s.label}</span>
              {s.detail && <span className="step-detail num">{s.detail}</span>}
              <span className="sr-only">
                , {s.state === "done" ? "complete" : s.state === "skipped" ? "not needed" : s.state === "failed" ? "not connected" : s.state}
              </span>
            </>
          );
          return (
            <li key={s.key} className={`step step-${s.state}`} data-step={s.key} aria-current={s.state === "current" ? "step" : undefined}>
              {s.key === "handoff" && onOpenSheet ? (
                <button type="button" className="step-body step-open" onClick={onOpenSheet} title="Open the 1-page ER intake sheet">
                  {body}
                </button>
              ) : (
                <span className="step-body">{body}</span>
              )}
            </li>
          );
        })}
      </ol>
    </nav>
  );
}

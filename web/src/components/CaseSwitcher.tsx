import { SCENARIOS, type ScenarioId } from "../lib/demo";
import { PetPortrait } from "./PetPortrait";

interface Props {
  value: ScenarioId;
  onChange: (id: ScenarioId) => void;
  /** A live visitor call is never thrown away by a stray click. */
  disabled?: boolean;
}

/** Compact header switcher between the two guided cases (Biscuit · dog, Mochi · cat). */
export function CaseSwitcher({ value, onChange, disabled = false }: Props) {
  return (
    <div className="case-switch" role="group" aria-label="Demo case">
      {Object.values(SCENARIOS).map((s) => (
        <button
          key={s.id}
          type="button"
          className={`case-opt${value === s.id ? " case-on" : ""}`}
          data-case={s.id}
          aria-pressed={value === s.id}
          aria-label={`${s.pet}, ${s.species}, ${s.subject}`}
          title={disabled ? "Finish the live call to switch cases" : `${s.pet} · ${s.species} · ${s.subject} (?demo=${s.flag})`}
          disabled={disabled}
          onClick={() => onChange(s.id)}
        >
          <span className="case-face" aria-hidden>
            <PetPortrait species={s.species} size={20} />
          </span>
          {s.pet}
        </button>
      ))}
    </div>
  );
}

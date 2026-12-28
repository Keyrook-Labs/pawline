import { ingestionClock } from "../lib/format";
import { DEFAULT_BANDS, TIER_LABEL, TIER_TONE, projectBands, scaleMaxFor, ticksFor, valueToX } from "../lib/meter";
import type { Assessment } from "../lib/types";

export const METER_W = 480;
export const METER_H = 104;
export const METER_X0 = 12;
export const METER_X1 = 468;
const BAND_Y = 24;
const BAND_H = 18;

interface Props {
  assessment: Assessment | null;
  previousDose?: number | null;
  previousRevision?: number | null;
}

function fmt(n: number): string {
  return Number.isInteger(n) ? String(n) : n.toFixed(1);
}

export function ToxinMeter({ assessment: a, previousDose = null, previousRevision = null }: Props) {
  const bands = a?.bands?.length ? a.bands : DEFAULT_BANDS;
  const any = a?.anyExposure ?? false;
  const dose = a && !any ? a.doseMgKg : null;
  const prev = !any && previousDose !== null && previousDose !== dose ? previousDose : null;
  const max = any ? 1 : scaleMaxFor(bands, dose, prev);
  const projected = projectBands(bands, max, METER_X0, METER_X1);
  const ticks = any ? [] : ticksFor(bands, max);
  const x = dose !== null ? valueToX(dose, max, METER_X0, METER_X1) : null;
  const px = prev !== null ? valueToX(prev, max, METER_X0, METER_X1) : null;
  const rev = a?.revision ?? null;
  const tone = a ? TIER_TONE[a.tier] : null;
  const emesis = a?.emesis;
  const blocked = emesis ? emesis.contraindications.filter((c) => !c.startsWith("Hydrogen")).length > 0 : false;

  return (
    <section className="card meter" aria-label="Toxicology threshold meter">
      <header className="card-head">
        <h2>Toxicology Threshold</h2>
        <span className="card-sub">
          {a ? `${a.compound} · ${a.species}` : "theobromine · dog (reference)"}
        </span>
        {a && <span className={`tier tier-${tone}`}>{TIER_LABEL[a.tier]}</span>}
      </header>

      <div className="meter-readout">
        <div className="dose">
          <span className="dose-num mono" data-testid="dose">
            {any ? "ANY" : dose !== null ? fmt(dose) : "—"}
          </span>
          <span className="dose-unit mono">{any ? "exposure" : "mg/kg"}</span>
        </div>
        <dl className="meter-facts mono">
          <div>
            <dt>Calc</dt>
            <dd>{a ? a.formula : "awaiting calculate_toxin_risk"}</dd>
          </div>
          <div>
            <dt>Weight</dt>
            <dd>{a ? `${a.weightLb.toFixed(1)} lb ↔ ${a.weightKg.toFixed(2)} kg` : "— lb ↔ — kg"}</dd>
          </div>
          <div>
            <dt>Toxin</dt>
            <dd>{a ? `${a.toxinName} · ${a.band}` : "—"}</dd>
          </div>
        </dl>
      </div>

      <svg
        className="meter-svg"
        viewBox={`0 0 ${METER_W} ${METER_H}`}
        role="img"
        aria-label={a ? `${fmt(a.doseMgKg)} milligrams per kilogram, ${a.band}` : "No dose calculated"}
      >
        {projected.map((b) => (
          <g key={b.label}>
            <rect
              x={b.x}
              y={BAND_Y}
              width={b.width}
              height={BAND_H}
              className={`band band-${TIER_TONE[b.tier]}${a && a.band === b.label ? " band-active" : ""}`}
            />
            <text x={b.x + 4} y={BAND_Y - 6} className="band-label">
              {b.label}
            </text>
          </g>
        ))}
        {projected.slice(1).map((b) => (
          <line key={`sep-${b.label}`} x1={b.x} x2={b.x} y1={BAND_Y} y2={BAND_Y + BAND_H + 6} className="sep" />
        ))}
        <line x1={METER_X0} x2={METER_X1} y1={BAND_Y + BAND_H} y2={BAND_Y + BAND_H} className="axis" />
        {ticks.map((t) => {
          const tx = valueToX(t, max, METER_X0, METER_X1);
          return (
            <text key={`t-${t}`} x={tx} y={BAND_Y + BAND_H + 17} className="tick" textAnchor={t === 0 ? "start" : t >= max ? "end" : "middle"}>
              {fmt(t)}
            </text>
          );
        })}

        {px !== null && (
          <g className="rev-prev" data-testid="rev-prev">
            <line x1={px} x2={px} y1={BAND_Y - 2} y2={BAND_Y + BAND_H + 2} className="prev-line" />
            <rect x={px - 4} y={BAND_Y + BAND_H / 2 - 4} width={8} height={8} className="prev-mark" transform={`rotate(45 ${px} ${BAND_Y + BAND_H / 2})`} />
            <text x={px} y={METER_H - 4} textAnchor="middle" className="rev-label">
              {`REV ${previousRevision ?? 1} · ${fmt(previousDose!)}`}
            </text>
          </g>
        )}
        {px !== null && x !== null && Math.abs(x - px) > 24 && (
          <g className="jump" data-testid="dose-jump">
            <line x1={Math.min(px, x) + 6} x2={Math.max(px, x) - 6} y1={METER_H - 22} y2={METER_H - 22} className="jump-line" />
            <path
              d={x > px ? `M ${x - 6} ${METER_H - 22} l -6 -3.5 v 7 z` : `M ${x + 6} ${METER_H - 22} l 6 -3.5 v 7 z`}
              className="jump-head"
            />
            <text x={(px + x) / 2} y={METER_H - 27} textAnchor="middle" className="jump-label">
              {`${dose! > prev! ? "+" : "−"}${fmt(Math.abs(dose! - prev!))} mg/kg`}
            </text>
          </g>
        )}
        {x !== null && (
          <g className="needle" data-testid="needle">
            <line x1={x} x2={x} y1={BAND_Y - 3} y2={BAND_Y + BAND_H} className="needle-line" />
            <path d={`M ${x - 5} ${BAND_Y + BAND_H + 8} h 10 l -5 -7 z`} className="needle-head" />
            <text x={x} y={METER_H - 4} textAnchor={x > METER_X1 - 40 ? "end" : x < METER_X0 + 40 ? "start" : "middle"} className="rev-label now">
              {`${rev ? `REV ${rev}` : "NOW"} · ${fmt(dose!)}`}
            </text>
          </g>
        )}
        {any && a && (
          <text x={METER_W / 2} y={METER_H - 8} textAnchor="middle" className="rev-label now">
            DOSE-INDEPENDENT · ANY EXPOSURE IS {TIER_LABEL[a.tier]}
          </text>
        )}
      </svg>

      <footer className="meter-foot">
        <div>
          <span className="k">Ingestion clock</span>
          <span className="v mono">{ingestionClock(a?.minutesSinceIngestion)}</span>
        </div>
        <div>
          <span className="k">Emesis</span>
          <span className={`v ${blocked ? "v-crit" : ""}`}>
            {!emesis
              ? "—"
              : blocked
                ? "Contraindicated"
                : `Vet-directed only · ${emesis.windowRemainingMin ?? "?"} min left`}
          </span>
        </div>
        <div className="grow">
          <span className="k">Expected signs</span>
          <span className="v">{a ? a.expectedSigns : "—"}</span>
        </div>
      </footer>
    </section>
  );
}

import {
  DEFAULT_BANDS, TIER_PRIORITY, TIER_TONE, bandAt, projectBands, scaleMaxFor, sentenceCase, tierHeadline, ticksFor, valueToX,
} from "../lib/meter";
import type { Assessment, CaseData, Pet, RedFlag } from "../lib/types";

interface Props {
  assessment: Assessment | null;
  caseData: CaseData | null;
  pet: Pet | null;
  previousDose?: number | null;
  previousRevision?: number | null;
  redFlag?: RedFlag | null;
  /** Watching the phone feed with no call yet. */
  listening?: boolean;
}

export function fmtDose(n: number): string {
  return Number.isInteger(n) ? String(n) : n.toFixed(1);
}

function plural(n: number, unit: string): string {
  const u = unit.trim();
  if (!u) return fmtDose(n);
  return `${fmtDose(n)} ${n === 1 || u.endsWith("s") ? u : `${u}s`}`;
}

/** Lily exposures (and grapes) have no mg/kg: the tier comes from contact alone. */
export function isDoseIndependent(a: Assessment): boolean {
  return a.anyExposure || a.doseMgKg === null;
}

/** One-line plain-English case summary, e.g. "2 bars of 70% dark chocolate (684 mg theobromine) · Ingested ~15 min ago · …". */
export function heroSummary(a: Assessment | null, c: CaseData | null): string[] {
  if (!a) return [];
  const amount = c?.amount || a.amountText || (a.amount === null ? "amount not reported" : plural(a.amount, a.unit ?? ""));
  const lily = a.toxin === "lilies";
  const parts = [
    lily
      ? `True lily: ${amount}`
      : a.anyExposure || a.totalMg === null
        ? `${amount} of ${a.toxinName}`
        : `${amount} of ${a.toxinName} (${Math.round(a.totalMg)} mg ${a.compound})`,
  ];
  const mins = a.minutesSinceIngestion ?? c?.minutesSinceIngestion ?? null;
  if (mins !== null && Number.isFinite(mins)) parts.push(`${lily ? "First contact" : "Ingested"} ~${Math.max(0, Math.round(mins))} min ago`);
  const directory = c?.erDirectory ?? "demo";
  if (c && directory === "none") parts.push("Nearest 24h ER · no clinic reserved");
  else if (c && directory === "verified") parts.push(`${c.erClinicName} · no bay reserved`);
  else if (c?.erBayCode && c.erClinicName) parts.push(`Simulated bay ${c.erBayCode} (demo) at ${c.erClinicName}`);
  return parts;
}

export const LISTENING_TITLE = "Listening for live Twilio PSTN calls...";

const FACT_ICON = {
  alert: "M12 8v5m0 3h.01M10 4 2 18h20L14 4a2.3 2.3 0 0 0-4 0Z",
  exposure: "M7 3h10m-7 0v7l-5 8a2 2 0 0 0 2 3h10a2 2 0 0 0 2-3l-5-8V3",
  time: "M12 7v5l3 2m6-2a9 9 0 1 1-18 0 9 9 0 0 1 18 0Z",
  destination: "M20 9c0 5-8 11-8 11S4 14 4 9a8 8 0 1 1 16 0Zm-5 0a3 3 0 1 0-6 0 3 3 0 0 0 6 0Z",
  transfer: "M3 12h18m-6-6 6 6-6 6",
};

/** The headline facts for a transfer made before any dose: the sign, then what is known. */
export function redFlagSummary(r: RedFlag): string[] {
  return [
    `Red flag: ${r.signs.join(", ")}`,
    r.toxinName ? `${r.toxinName} reported` : "Exposure not yet known",
    "Transferred without waiting for weight or amount",
  ];
}

export function emesisCallout(a: Assessment | null): { text: string; crit: boolean } | null {
  const e = a?.emesis;
  if (!e) return null;
  const blocked = e.contraindications.filter((x) => !x.startsWith("Hydrogen")).length > 0;
  if (blocked) return { text: "Emesis contraindicated", crit: true };
  if (a.species === "cat") return { text: "No home emesis · vet decontamination only", crit: true };
  if (e.vetMayConsider) {
    const window = e.windowRemainingMin === null ? "time eaten unknown" : `${e.windowRemainingMin} min window`;
    return { text: `Emesis vet-directed only · ${window}`, crit: false };
  }
  return { text: "Do not induce vomiting at home", crit: false };
}

export function ClinicalHero({
  assessment: a, caseData: c, pet, previousDose = null, previousRevision = null, redFlag = null, listening = false,
}: Props) {
  // A red flag outranks a half-known case: it is critical whether or not a dose was ever computed.
  const red = redFlag && !a ? redFlag : null;
  const tier = c?.tier ?? a?.tier ?? (red ? "CRITICAL_ER" : null);
  const tone = tier ? TIER_TONE[tier] : "idle";
  const name = c?.petName ?? pet?.name ?? red?.petName ?? null;
  const rev = c?.revision ?? a?.revision ?? null;
  const facts = red ? redFlagSummary(red) : heroSummary(a, c);
  const emesis = emesisCallout(a);
  const minutes = a?.minutesSinceIngestion ?? c?.minutesSinceIngestion;
  const factIcons = red
    ? [FACT_ICON.exposure, FACT_ICON.transfer]
    : [FACT_ICON.exposure, ...(Number.isFinite(minutes) ? [FACT_ICON.time] : []), FACT_ICON.destination];
  const supportingFacts = red ? facts.slice(1) : facts;

  let title: string;
  if (red) title = `${name ?? (red.species ? `Your ${red.species}` : "This pet")} needs a vet now`;
  else if (tier) title = tierHeadline(tier, name);
  else if (pet) title = `${pet.name}'s record is open`;
  else if (listening) title = LISTENING_TITLE;
  else title = "Ready for the next caller";

  const pill = red
    ? "P1 · Red-flag transfer"
    : tier
      ? [TIER_PRIORITY[tier], c ? `Case ${c.caseId}` : "Case pending", rev ? `Rev ${rev}` : null].filter(Boolean).join(" · ")
      : pet
        ? "Record verified · Listening for the exposure"
        : listening
          ? "Phone calls only · simulator hidden"
          : "No active case · Line idle";

  return (
    <section className="hero" aria-label="Clinical summary">
      <div className="hero-head">
        <h1 className="hero-title">{title}</h1>
        <span className={`status-pill tone-${tone}`}>
          <i aria-hidden />
          {pill}
        </span>
      </div>

      <div className={`dose-card tone-${tone}`}>
        <div className="figure">
          <span className="figure-label">{red ? "Red flag" : a && isDoseIndependent(a) ? "Reported contact" : a ? "Estimated dose" : "Dose pending"}</span>
          <div className="figure-value">
            <span className="figure-num" data-testid="dose">
              {red ? "Now" : a ? (a.anyExposure || a.doseMgKg === null ? "Any" : fmtDose(a.doseMgKg)) : "—"}
            </span>
            <span className="figure-unit">{red ? "vet transfer" : a && isDoseIndependent(a) ? "exposure" : "mg/kg"}</span>
          </div>
        </div>
        {red ? (
          <div className="dose-red">
            <svg viewBox="0 0 24 24" width="25" height="25" fill="none" stroke="currentColor" strokeWidth="1.6" strokeLinecap="round" strokeLinejoin="round" aria-hidden>
              <path d={FACT_ICON.alert} />
            </svg>
            <strong>{facts[0]}</strong>
          </div>
        ) : <DoseSpectrum assessment={a} previousDose={previousDose} previousRevision={previousRevision} />}
      </div>

      {supportingFacts.length > 0 && (
        <ul className="hero-facts">
          {supportingFacts.map((fact, i) => (
            <li key={fact}>
              <svg viewBox="0 0 24 24" width="15" height="15" fill="none" stroke="currentColor" strokeWidth="1.7" strokeLinecap="round" strokeLinejoin="round" aria-hidden>
                <path d={factIcons[i]} />
              </svg>
              {fact}
            </li>
          ))}
        </ul>
      )}
      {a && (
        <div className="hero-chips">
          {emesis && <span className={`callout${emesis.crit ? " callout-crit" : ""}`}>{emesis.text}</span>}
          <span className="callout callout-quiet">Expected signs: {a.expectedSigns}</span>
        </div>
      )}
    </section>
  );
}

export function DoseSpectrum({
  assessment: a,
  previousDose = null,
  previousRevision = null,
}: {
  assessment: Assessment | null;
  previousDose?: number | null;
  previousRevision?: number | null;
}) {
  const bands = a?.bands?.length ? a.bands : DEFAULT_BANDS;
  const any = !!a && isDoseIndependent(a);
  const dose = a && !any ? a.doseMgKg : null;
  const prev = !any && previousDose !== null && previousDose !== dose ? previousDose : null;
  const max = any ? 1 : scaleMaxFor(bands, dose, prev);
  const projected = any ? [] : projectBands(bands, max, 0, 100);
  const ticks = any ? [] : ticksFor(bands, max);
  const crowded = ticks.some((t, i) => i > 0 && t - ticks[i - 1] < max * 0.1);
  const visibleTicks = crowded ? [ticks[0], ticks[ticks.length - 1]] : ticks;
  const x = dose !== null ? valueToX(dose, max, 0, 100) : null;
  const px = prev !== null ? valueToX(prev, max, 0, 100) : null;
  const active = dose !== null ? bandAt(bands, dose).label : null;
  const rev = a?.revision ?? null;
  // Hard stops and graduations share the same scale as the current and previous doses.
  const stops = projected.map((b) => `var(--${TIER_TONE[b.tier]}) ${b.x}% ${valueToX(b.end, max, 0, 100)}%`);
  const background = any ? undefined : `linear-gradient(90deg, ${stops.join(", ")})`;
  // Choose a 1/2/5 interval with at most ten major divisions, each split into fifths.
  const magnitude = 10 ** Math.floor(Math.log10(max / 10));
  const major = ([1, 2, 5].find((n) => n * magnitude >= max / 10) ?? 10) * magnitude;
  const graduation = major / 5;
  const columns = crowded ? undefined : projected.map((b) => `${b.width}fr`).join(" ");

  return (
    <div className={`spectrum${any ? " spectrum-contact" : ""}`} role="img" aria-label={a ? `${dose === null ? "Any exposure" : `${fmtDose(dose)} mg/kg`}, ${sentenceCase(a.band)}` : "No dose calculated"}>
      <div className="spectrum-head">
        <span className="spectrum-title">
          {a
            ? any
              ? `${a.toxinName.charAt(0).toUpperCase()}${a.toxinName.slice(1)} in a ${a.species}: dose-independent`
              : `${sentenceCase(a.compound)} dose in a ${a.species}`
            : "Reference: theobromine in dogs"}
        </span>
        {prev !== null && dose !== null ? (
          <span className="delta" data-testid="dose-jump">
            Rev {previousRevision ?? 1} ({fmtDose(prev)}) <span className="delta-arrow">→</span> Rev {rev ?? (previousRevision ?? 1) + 1} ({fmtDose(dose)})
            <span className={`delta-chip ${dose > prev ? "up" : "down"}`}>
              {dose > prev ? "+" : "−"}
              {fmtDose(Math.abs(dose - prev))}
            </span>
          </span>
        ) : a && !any ? (
          <span className="delta muted">{a.formula}</span>
        ) : null}
      </div>

      {!any && (
        <div className={`spectrum-bands${crowded ? " crowded" : ""}`} style={{ gridTemplateColumns: columns }} aria-hidden>
          {projected.map((b) => (
            <span key={b.label} className={`band-label band-${TIER_TONE[b.tier]}${active === b.label ? " on" : ""}`}>
              <i />
              {sentenceCase(b.label)}{crowded && ` ≥${fmtDose(b.start)}`}
            </span>
          ))}
        </div>
      )}

      <div className="track" style={{ background }}>
        {!any && Array.from({ length: Math.ceil(max / graduation) }, (_, i) => (
          <span
            key={i}
            aria-hidden
            className={i % 5 ? "graduation" : "graduation major"}
            style={{ left: `${valueToX(i * graduation, max, 0, 100)}%` }}
          />
        ))}
        {projected.slice(1).map((b) => (
          <span key={`n-${b.label}`} className="notch" style={{ left: `${b.x}%` }} aria-hidden />
        ))}
        {px !== null && <span className="ghost" style={{ left: `${px}%` }} data-testid="rev-prev" title={`Rev ${previousRevision ?? 1}`} />}
        {x !== null && <span className="bead" style={{ left: `${x}%` }} data-testid="needle" />}
      </div>

      {any ? (
        <div className="spectrum-any">Any exposure is {sentenceCase(a!.band)}</div>
      ) : (
        <div className="ticks" aria-hidden>
          {visibleTicks.map((t) => {
            const tx = valueToX(t, max, 0, 100);
            const last = t >= max;
            return (
              <span key={t} className={`tick${t === 0 ? " first" : last ? " last" : ""}`} style={{ left: `${tx}%` }}>
                {fmtDose(t)}
                {last ? " mg/kg" : ""}
              </span>
            );
          })}
        </div>
      )}
    </div>
  );
}

import { latestDiff } from "../lib/diff";
import { ingestionClock } from "../lib/format";
import { TIER_LABEL, TIER_TONE } from "../lib/meter";
import type { Assessment, CaseData, Pet, Revision } from "../lib/types";

interface Props {
  caseData: CaseData | null;
  pet: Pet | null;
  assessment: Assessment | null;
  revisions: Revision[];
}

export function TriageChart({ caseData: c, pet, assessment: a, revisions }: Props) {
  const diff = latestDiff(revisions);
  const rows: [string, string][] = c
    ? [
        ["Patient", c.petName ? `${c.petName} · ${c.breed}` : `Unverified ${c.species}`],
        ["Weight", `${c.weightLb.toFixed(1)} lb · ${c.weightKg.toFixed(2)} kg`],
        ["Owner", c.owner ? `${c.owner}${c.allergies ? ` · allergy: ${c.allergies}` : ""}${c.chronic ? ` · ${c.chronic}` : ""}` : "unverified caller"],
        ["Exposure", `${c.toxinName} · ${c.amount}`],
        ["Dose", `${Math.round(c.totalMg)} mg ${c.compound} → ${c.doseMgKg.toFixed(1)} mg/kg`],
        ["Ingested", `${ingestionClock(a?.minutesSinceIngestion ?? c.minutesSinceIngestion)} · signs: ${c.symptoms}`],
        ["ER bay", `${c.erBayCode} · ${c.erBayPriority} · ${c.erClinicName}`],
        ["Status", c.status.replace(/_/g, " ")],
      ]
    : pet
      ? [
          ["Patient", `${pet.name} · ${pet.breed}`],
          ["Weight", `${pet.weightLb.toFixed(1)} lb · ${pet.weightKg.toFixed(2)} kg`],
          ["Owner", `${pet.owner}${pet.allergies ? ` · allergy: ${pet.allergies}` : ""}${pet.chronic ? ` · ${pet.chronic}` : ""}`],
          ["Age", pet.age],
        ]
      : [];

  return (
    <section className="card chart" aria-label="Active triage chart">
      <header className="card-head">
        <h2>Triage Chart</h2>
        <span className="card-sub mono">{c ? `${c.caseId} R${c.revision}` : "no case open"}</span>
        {c && <span className={`tier tier-${TIER_TONE[c.tier]}`}>{TIER_LABEL[c.tier]}</span>}
      </header>
      {rows.length === 0 ? (
        <p className="empty">
          Verify a clinic PIN or describe the pet. <span className="mono">create_or_update_triage_case</span> opens the
          chart and holds an ER intake bay.
        </p>
      ) : (
        <dl className="kv">
          {rows.map(([k, v]) => (
            <div key={k}>
              <dt>{k}</dt>
              <dd className={k === "Dose" || k === "ER bay" || k === "Weight" ? "mono" : undefined}>{v}</dd>
            </div>
          ))}
        </dl>
      )}

      <div className="diff">
        <div className="diff-head">
          <span>Revision diff</span>
          <span className="mono">{diff ? `REV ${diff.from} → REV ${diff.to}` : c ? `REV ${c.revision}` : "—"}</span>
        </div>
        {diff ? (
          <>
            <table className="diff-table mono">
              <tbody>
                {diff.rows.map((r) => (
                  <tr key={r.field} className={`dir-${r.direction}`}>
                    <th scope="row">{r.label}</th>
                    <td className="before">{r.before}</td>
                    <td className="arrow">→</td>
                    <td className="after">{r.after}</td>
                  </tr>
                ))}
              </tbody>
            </table>
            <p className="diff-reason">{diff.reason}</p>
          </>
        ) : (
          <p className="empty small">Caller corrections (barge-in) amend the case with a field-by-field diff.</p>
        )}
      </div>
    </section>
  );
}

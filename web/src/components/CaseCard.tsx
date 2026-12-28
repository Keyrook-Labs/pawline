import { latestDiff, rankDiffRows } from "../lib/diff";
import { TIER_LABEL, TIER_TONE } from "../lib/meter";
import type { Assessment, CaseData, Pet, Revision, TranscriptEntry } from "../lib/types";

interface Props {
  caseData: CaseData | null;
  pet: Pet | null;
  assessment: Assessment | null;
  revisions: Revision[];
}

export const MAX_DIFF_ROWS = 3;

/** "Triage level" → "triage level", while "ER bay" keeps its acronym. */
const midSentence = (label: string) => (/^[A-Z]{2}/.test(label) ? label : label.charAt(0).toLowerCase() + label.slice(1));

/** Key clinical facts as two short sentences of plain prose. */
export function caseSummary(c: CaseData | null, pet: Pet | null): { story: string; owner: string | null } | null {
  const allergy = (a: string | null | undefined) => (a ? ` · allergy: ${a}` : "");
  if (c) {
    const who = c.petName ? `${c.petName}, a ${c.weightLb.toFixed(0)} lb ${(c.breed ?? c.species).toLowerCase()},` : `An unverified ${c.weightLb.toFixed(0)} lb ${c.species}`;
    const signs = c.symptoms && c.symptoms !== "none reported" ? ` and now shows ${c.symptoms}` : "";
    return { story: `${who} ate ${c.amount} of ${c.toxinName}${signs}.`, owner: c.owner ? `Owner ${c.owner}${allergy(c.allergies)}.` : null };
  }
  if (pet) {
    return {
      story: `${pet.name}, a ${pet.weightLb} lb ${pet.breed.toLowerCase()}, is on file at ${pet.clinic ?? "the home clinic"}.`,
      owner: `Owner ${pet.owner}${allergy(pet.allergies)}.`,
    };
  }
  return null;
}

export function CaseCard({ caseData: c, pet, assessment: a, revisions }: Props) {
  const diff = latestDiff(revisions);
  const ranked = diff ? rankDiffRows(diff.rows) : [];
  const shown = ranked.slice(0, MAX_DIFF_ROWS);
  // Total milligrams follows from substance and amount, so it isn't listed again.
  const rest = ranked.slice(MAX_DIFF_ROWS).filter((r) => r.field !== "totalMg");
  const summary = caseSummary(c, pet);

  return (
    <section className="case" aria-label="Triage case">
      <header className="case-head">
        <div className="case-title">
          <h2>{c ? `Case ${c.caseId}` : "Triage case"}</h2>
          <span className="case-sub">
            {c ? `Rev ${c.revision} · ${c.status === "HANDOFF" ? "handed off" : c.status.toLowerCase().replace(/_/g, " ")}` : "Opens once the dose is known"}
          </span>
        </div>
        {c && <span className={`soft-pill tone-${TIER_TONE[c.tier]}`}>{TIER_LABEL[c.tier]}</span>}
      </header>

      {summary ? (
        <p className="case-prose">
          {summary.story}
          {summary.owner && <span className="case-owner"> {summary.owner}</span>}
        </p>
      ) : (
        <p className="empty">Verify a clinic PIN or describe the pet. Pawline opens the case and holds an ER intake bay.</p>
      )}

      <div className="changes">
        <h3>{diff ? `What changed in Rev ${diff.to}` : "Revision history"}</h3>
        {diff ? (
          <>
            <ul className="change-list">
              {shown.map((r) => (
                <li key={r.field} className={`change dir-${r.direction}`}>
                  <span className="change-k">{r.label}</span>
                  <span className="change-v">
                    {r.before !== "—" && <s>{r.before}</s>}
                    <span className="change-arrow" aria-hidden>
                      →
                    </span>
                    <strong>{r.after}</strong>
                  </span>
                </li>
              ))}
            </ul>
            {rest.length > 0 && <p className="change-more">Also updated: {rest.map((r) => midSentence(r.label)).join(", ")}</p>}
          </>
        ) : (
          <p className="empty small">
            {a ? "Rev 1 is on file. A caller correction amends the case and shows the field-by-field change here." : "Caller corrections amend the case with a field-by-field diff."}
          </p>
        )}
      </div>
    </section>
  );
}

interface ExchangeProps {
  entries: TranscriptEntry[];
  onOpen: () => void;
}

/** Most recent caller line plus the agent reply it cut into (with rolled-back characters). */
export function latestExchange(entries: TranscriptEntry[]): { caller: TranscriptEntry | null; cut: TranscriptEntry | null } {
  const callerIdx = entries.map((e) => e.role === "caller" && e.kind !== "dtmf").lastIndexOf(true);
  const caller = callerIdx >= 0 ? entries[callerIdx] : null;
  let cut: TranscriptEntry | null = null;
  for (let i = (callerIdx >= 0 ? callerIdx : entries.length) - 1; i >= 0; i--) {
    const e = entries[i];
    if (e.role === "agent") {
      if (e.rolledBack) cut = e;
      break;
    }
  }
  return { caller, cut };
}

export function LatestExchange({ entries, onOpen }: ExchangeProps) {
  const { caller, cut } = latestExchange(entries);
  const rolled = cut?.rolledBack?.length ?? 0;
  return (
    <section className="exchange" aria-label="Latest voice exchange">
      <header className="exchange-head">
        <h3>Latest voice exchange</h3>
        {caller?.interruptedAtMs != null || cut ? <span className="soft-pill tone-urgent">Barge-in</span> : null}
      </header>
      {caller ? (
        <>
          <p className="exchange-quote">“{caller.text}”</p>
          <div className="exchange-foot">
          <p className="exchange-meta">
            {cut ? (
              <>
                <span className="t-crit num">{rolled}</span> unheard characters rolled back
              </>
            ) : (
              "Caller · " + (caller.lang.toLowerCase().startsWith("es") ? "Spanish" : "English")
            )}
          </p>
          <TranscriptLink onOpen={onOpen} />
          </div>
        </>
      ) : (
        <div className="exchange-foot">
          <p className="exchange-meta">The caller's latest words and any barge-in appear here.</p>
          <TranscriptLink onOpen={onOpen} />
        </div>
      )}
    </section>
  );
}

function TranscriptLink({ onOpen }: { onOpen: () => void }) {
  return (
    <button className="link-btn" onClick={onOpen}>
      View full transcript →
    </button>
  );
}

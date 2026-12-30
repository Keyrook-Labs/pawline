import { latestDiff, rankDiffRows } from "../lib/diff";
import { TIER_LABEL, TIER_TONE } from "../lib/meter";
import type { Assessment, CaseData, Pet, Revision, TranscriptEntry } from "../lib/types";

interface Props {
  caseData: CaseData | null;
  pet: Pet | null;
  assessment: Assessment | null;
  revisions: Revision[];
  /** A red flag went to the vet before any dose, so no case exists. */
  redFlag?: boolean;
}

export const MAX_DIFF_ROWS = 3;

const LILY_LABELS: Record<string, string> = { amount: "Exposure", minutesReported: "First contact" };

/** Short enough to share the header with the case ID and the tier pill. */
const STATUS_TEXT: Record<string, string> = {
  HANDOFF: "vet bridging",
  HANDOFF_PENDING: "vet next",
  HOLDING_BAY: "demo bay",
  VET_ACCEPTED: "vet accepted",
  TRANSFERRED: "transferred",
  TRANSFER_FAILED: "vet not connected",
};

/** "Triage level" → "triage level", while "ER bay" keeps its acronym. */
const midSentence = (label: string) => (/^[A-Z]{2}/.test(label) ? label : label.charAt(0).toLowerCase() + label.slice(1));

/** A readable intake narrative for clinicians who need to relay the case aloud. */
export function caseSummary(c: CaseData | null, pet: Pet | null): { story: string; owner: string | null } | null {
  const allergy = (a: string | null | undefined) => (a ? ` · allergy: ${a}` : "");
  if (c) {
    const lb = c.weightLb === null ? "" : `${c.weightLb.toFixed(0)} lb `;
    const who = c.petName ? `${c.petName}, a ${lb}${(c.breed ?? c.species).toLowerCase()},` : `An unverified ${lb}${c.species}`;
    const signs = c.symptoms && c.symptoms !== "none reported" ? ` and now shows ${c.symptoms}` : "";
    const what = c.toxin === "lilies" ? `had a true-lily exposure: ${c.amount}` : `ate ${c.amount} of ${c.toxinName}`;
    return { story: `${who} ${what}${signs}.`, owner: c.owner ? `Owner ${c.owner}${allergy(c.allergies)}.` : null };
  }
  if (pet) {
    return {
      story: `${pet.name}, a ${pet.weightLb} lb ${pet.breed.toLowerCase()}, is on file at ${pet.clinic ?? "the home clinic"}.`,
      owner: `Owner ${pet.owner}${allergy(pet.allergies)}.`,
    };
  }
  return null;
}

export function CaseCard({ caseData: c, pet, assessment: a, revisions, redFlag = false }: Props) {
  const diff = latestDiff(revisions);
  // A lily is touched, licked or groomed off the fur, so its rows aren't about "amount eaten".
  const lily = c?.toxin === "lilies";
  const rows = diff ? diff.rows.map((r) => (lily && LILY_LABELS[r.field] ? { ...r, label: LILY_LABELS[r.field] } : r)) : [];
  const ranked = rankDiffRows(rows);
  const shown = ranked.slice(0, MAX_DIFF_ROWS);
  // Total milligrams follows from substance and amount, so it isn't listed again.
  const rest = ranked.slice(MAX_DIFF_ROWS).filter((r) => r.field !== "totalMg");
  const patient = c ?? pet;
  const patientDetail = patient
    ? [patient.breed ?? (c && !c.petName ? null : patient.species), patient.weightLb != null ? `${patient.weightLb} lb` : null].filter(Boolean).join(" · ")
    : "";
  const narrative = caseSummary(c, pet);
  const owner = patient?.owner;
  const allergy = patient?.allergies;
  const reportedSigns = c?.symptoms && c.symptoms !== "none reported" ? c.symptoms : null;

  return (
    <section className="case" aria-label="Triage case">
      <header className="case-head">
        <div className="case-title">
          <h2>{c ? `Case ${c.caseId}` : "Triage case"}</h2>
          <span className="case-sub">
            {c ? `Rev ${c.revision} · ${STATUS_TEXT[c.status] ?? c.status.toLowerCase().replace(/_/g, " ")}` : redFlag ? "Red flag first" : "Intake pending"}
          </span>
        </div>
        {c && <span className={`soft-pill tone-${TIER_TONE[c.tier]}`}>{TIER_LABEL[c.tier]}</span>}
      </header>

      {patient ? (
        <dl className="case-facts">
          <div>
            <dt>Patient</dt>
            <dd>{c ? c.petName ?? `Unverified ${c.species}` : pet?.name}</dd>
            {patientDetail && <dd className="case-fact-detail">{patientDetail}</dd>}
          </div>
          <div>
            <dt>{c ? "Exposure" : "Home clinic"}</dt>
            <dd>{c ? lily ? "True lily" : c.toxinName : pet?.clinic ?? "On file"}</dd>
            {c?.amount && <dd className="case-fact-detail">{c.amount}</dd>}
          </div>
          {reportedSigns && <div className="case-fact-alert"><dt>Reported signs</dt><dd>{reportedSigns}</dd></div>}
          {(owner || allergy) && (
            <div>
              <dt>Owner</dt>
              {owner && <dd>{owner}</dd>}
              {allergy && <dd className="case-fact-detail">allergy: {allergy}</dd>}
            </div>
          )}
        </dl>
      ) : (
        <p className="empty">{redFlag ? "Exposure details in the vet briefing" : "Enter a clinic PIN or describe the pet."}</p>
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
          <p className="empty small">{a ? "Rev 1 · initial assessment" : "Awaiting assessment"}</p>
        )}
      </div>
      {narrative && (
        <details className="transfer-details case-narrative">
          <summary>Intake narrative</summary>
          <p>{narrative.story} {narrative.owner}</p>
        </details>
      )}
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

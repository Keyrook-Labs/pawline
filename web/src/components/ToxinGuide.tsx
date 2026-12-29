/**
 * Toxin Guide drawer: a what-if dose check and the 12 modeled toxins side by side, so a clinician can verify what
 * the voice agent says. Numbers come from the reference API; see `lib/toxGuide.ts`.
 */
import { useEffect, useRef, useState } from "react";
import { sentenceCase, TIER_LABEL } from "../lib/meter";
import {
  DEFAULT_FORM, buildCheck, checkToxin, formFromAssessment, loadCatalog, pickToxin, speciesSummary, unitFor,
  type Catalog, type CheckOutcome, type CheckPayload, type CheckResult, type GuideForm, type ReferenceToxin,
  type Species, type SpeciesReference,
} from "../lib/toxGuide";
import type { Assessment } from "../lib/types";

const SPECIES: { id: Species; label: string }[] = [
  { id: "dog", label: "Dog" },
  { id: "cat", label: "Cat" },
];

const title = (name: string) => name.charAt(0).toUpperCase() + name.slice(1);

export function GuideResult({ result: r }: { result: CheckResult }) {
  return (
    <section className={`tg-result tg-${r.urgency.toLowerCase()}`} aria-label="Result">
      <p className="tg-verdict">
        <strong>{r.urgency}</strong>
        <span>{TIER_LABEL[r.tier]}</span>
        <span className="tg-dose num">{r.doseMgKg === null ? "Any exposure" : `${r.doseMgKg.toFixed(1)} mg/kg`}</span>
      </p>
      <p className="tg-formula">{r.formula}</p>
      <p>
        {sentenceCase(r.band)} · expect {r.expectedSigns}
      </p>
      {r.assumption && <p className="tg-note">{r.assumption}</p>}
      <dl className="tg-facts">
        <dt>Mechanism</dt>
        <dd>{r.mechanism}</dd>
        <dt>Emesis</dt>
        <dd>
          <p>{r.emesis.instruction}</p>
          {r.emesis.contraindications.length > 0 && (
            <ul>
              {r.emesis.contraindications.map((c) => (
                <li key={c}>{c}</li>
              ))}
            </ul>
          )}
        </dd>
        {r.erProtocol.length > 0 && (
          <>
            <dt>ER protocol</dt>
            <dd>
              <ol>
                {r.erProtocol.map((step) => (
                  <li key={step}>{step}</li>
                ))}
              </ol>
            </dd>
          </>
        )}
        <dt>Warnings</dt>
        <dd>
          <ul>
            {r.warnings.map((w) => (
              <li key={w}>{w}</li>
            ))}
          </ul>
        </dd>
        <dt>Source</dt>
        <dd>
          {r.citations.map((c) => (
            <p key={c.text}>
              {c.url ? (
                <a href={c.url} target="_blank" rel="noopener noreferrer">
                  {c.text}
                </a>
              ) : (
                c.text
              )}
            </p>
          ))}
          {r.thresholdNote && <p className="tg-note">{r.thresholdNote}</p>}
        </dd>
      </dl>
      <p className="tg-note">{r.scope}</p>
    </section>
  );
}

/** Reload the case on screen into the form. Its signs are not an input, so say which ones are left out. */
export function CaseNote({ caseId, symptoms, onLoad }: { caseId: string; symptoms: string[]; onLoad: () => void }) {
  return (
    <div className="tg-case">
      <button type="button" className="link-btn" onClick={onLoad}>
        Load the figures from case {caseId}
      </button>
      {symptoms.length > 0 && (
        <p>
          The case also reports <strong>{symptoms.join(", ")}</strong>. Signs are not part of this check.
        </p>
      )}
    </div>
  );
}

function Cell({ reference }: { reference: SpeciesReference }) {
  const s = speciesSummary(reference);
  return (
    <td className={`tg-${s.urgency.toLowerCase()}`}>
      <i className="tg-dot" aria-hidden />
      <span className="sr-only">{s.urgency} </span>
      {s.text}
    </td>
  );
}

export function GuideTable({ catalog, selected, onPick }: {
  catalog: Catalog;
  selected: string;
  onPick: (t: ReferenceToxin) => void;
}) {
  return (
    <section className="tg-table" aria-label="All modeled toxins">
      <h3>All {catalog.count} toxins</h3>
      <table>
        <thead>
          <tr>
            <th scope="col">Toxin</th>
            <th scope="col">Dog</th>
            <th scope="col">Cat</th>
          </tr>
        </thead>
        <tbody>
          {catalog.toxins.map((t) => (
            <tr key={t.key} className={t.key === selected ? "tg-on" : undefined}>
              <th scope="row">
                <button type="button" aria-pressed={t.key === selected} onClick={() => onPick(t)}>
                  {title(t.name)}
                </button>
              </th>
              <Cell reference={t.species.dog} />
              <Cell reference={t.species.cat} />
            </tr>
          ))}
        </tbody>
      </table>
      <p className="tg-note">
        Dot colour is urgency: red critical ER, amber urgent ER or vet callback, green monitor. {catalog.disclaimer}
      </p>
    </section>
  );
}

interface Props {
  open: boolean;
  onClose: () => void;
  /** The case on screen, if any: the form starts from it each time the guide opens. */
  assessment: Assessment | null;
  caseId: string | null;
}

export function ToxinGuide({ open, onClose, assessment, caseId }: Props) {
  const [catalog, setCatalog] = useState<Catalog | null>(null);
  const [failed, setFailed] = useState(false);
  const [form, setForm] = useState<GuideForm>(DEFAULT_FORM);
  const [answer, setAnswer] = useState<{ key: string; outcome: CheckOutcome } | null>(null);
  const drawerRef = useRef<HTMLElement>(null);
  const closeRef = useRef<HTMLButtonElement>(null);
  // The console re-renders ten times a second: keep the latest callback without re-running the focus effect.
  const close = useRef(onClose);
  close.current = onClose;

  useEffect(() => {
    if (!open) return;
    if (assessment) setForm(formFromAssessment(assessment));
    const opener = document.activeElement as HTMLElement | null;
    closeRef.current?.focus();
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Escape") close.current();
    };
    window.addEventListener("keydown", onKey);
    return () => {
      window.removeEventListener("keydown", onKey);
      opener?.focus?.();
    };
    // Pre-fill once per opening: later snapshots must not overwrite what the vet typed.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [open]);

  useEffect(() => {
    if (!open || catalog) return;
    const ac = new AbortController();
    setFailed(false);
    loadCatalog(ac.signal).then(setCatalog, () => {
      if (!ac.signal.aborted) setFailed(true);
    });
    return () => ac.abort();
  }, [open, catalog]);

  const toxin = catalog?.toxins.find((t) => t.key === form.toxin) ?? null;
  const request = toxin ? buildCheck(form, toxin) : null;
  const key = request && "payload" in request ? JSON.stringify(request.payload) : "";

  useEffect(() => {
    if (!open || !key) return;
    const ac = new AbortController();
    const timer = window.setTimeout(() => {
      void checkToxin(JSON.parse(key) as CheckPayload, ac.signal).then((outcome) => {
        if (!ac.signal.aborted) setAnswer({ key, outcome });
      });
    }, 150);
    return () => {
      window.clearTimeout(timer);
      ac.abort();
    };
  }, [open, key]);

  if (!open) return null;
  // A result is shown only next to the inputs that produced it.
  const outcome = answer && answer.key === key ? answer.outcome : null;
  const set = (patch: Partial<GuideForm>) => setForm((f) => ({ ...f, ...patch }));
  const independent = toxin?.species[form.species].doseIndependent ?? false;
  const number = (field: "weight" | "amount" | "minutes", label: string, placeholder: string) => (
    <label className="tg-field">
      <span>{label}</span>
      <input
        name={field}
        type="text"
        inputMode="decimal"
        autoComplete="off"
        value={form[field]}
        placeholder={placeholder}
        onChange={(e) => set({ [field]: e.target.value })}
      />
    </label>
  );

  return (
    <aside className="drawer guide" aria-label="Toxin guide" ref={drawerRef}>
      <header className="drawer-head">
        <div>
          <h2>Toxin Guide</h2>
          <p className="section-sub">The voice line's dose engine · no language model</p>
        </div>
        <button type="button" ref={closeRef} className="btn btn-soft" onClick={onClose}>
          Close
        </button>
      </header>
      {failed && <p className="tg-hint">Could not load the reference. Close the guide and open it again to retry.</p>}
      {!failed && !catalog && <p className="tg-hint">Loading the reference…</p>}
      {catalog && toxin && (
        <>
          <form className="tg-form" aria-label="Dose check" onSubmit={(e) => e.preventDefault()}>
            <label className="tg-field tg-wide">
              <span>Toxin</span>
              <select
                name="toxin"
                value={toxin.key}
                onChange={(e) => {
                  const next = catalog.toxins.find((t) => t.key === e.target.value);
                  if (next) setForm((f) => pickToxin(f, next));
                }}
              >
                {catalog.toxins.map((t) => (
                  <option key={t.key} value={t.key}>
                    {title(t.name)}
                  </option>
                ))}
              </select>
            </label>
            <div className="tg-field tg-half" role="group" aria-label="Species">
              <span>Species</span>
              <div className="tg-seg">
                {SPECIES.map((s) => (
                  <button
                    key={s.id}
                    type="button"
                    data-species={s.id}
                    aria-pressed={form.species === s.id}
                    onClick={() => set({ species: s.id })}
                  >
                    {s.label}
                  </button>
                ))}
              </div>
            </div>
            <div className="tg-half">{number("weight", "Weight (kg)", independent ? "not needed" : "required")}</div>
            {number("amount", "Amount", independent ? "not needed" : "required")}
            <label className="tg-field">
              <span>Unit</span>
              <select name="unit" value={unitFor(form, toxin)} onChange={(e) => set({ unit: e.target.value })}>
                {toxin.units.map((u) => (
                  <option key={u.unit} value={u.unit}>
                    {u.label}
                  </option>
                ))}
              </select>
            </label>
            {number("minutes", "Minutes ago", "unknown")}
          </form>
          {assessment && caseId && (
            <CaseNote
              caseId={caseId}
              symptoms={assessment.symptoms}
              onLoad={() => setForm(formFromAssessment(assessment))}
            />
          )}
          <div aria-live="polite">
            {request && "hint" in request ? (
              <p className="tg-hint">{request.hint}</p>
            ) : !outcome ? (
              <p className="tg-hint">Checking…</p>
            ) : outcome.ok ? (
              <GuideResult result={outcome.result} />
            ) : (
              <p className="tg-hint">{outcome.error}</p>
            )}
          </div>
          <GuideTable
            catalog={catalog}
            selected={toxin.key}
            onPick={(t) => {
              setForm((f) => pickToxin(f, t));
              if (drawerRef.current) drawerRef.current.scrollTop = 0;
            }}
          />
        </>
      )}
    </aside>
  );
}

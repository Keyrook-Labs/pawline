/**
 * The 1-page Veterinary ER SBAR intake sheet.
 *
 * One component for both surfaces: the in-app white-paper preview and `@media print`. All type is sized
 * relative to the paper's own width, so what the preview shows is what prints, on one page.
 */
import { useEffect, useLayoutEffect, useRef, useState } from "react";
import type { SbarBrief, SbarKey, TrailRow } from "../lib/sbar";
import { downloadSbar } from "../lib/sbarExport";
import { SbarActions } from "./SbarCard";

export function sheetStamp(at: Date): string {
  return at.toLocaleString("en-US", { dateStyle: "medium", timeStyle: "short" });
}

/** Revision times are server epoch seconds; anything that isn't a real timestamp is left blank. */
export function trailTime(at: number): string {
  return at > 1e9 ? new Date(at * 1000).toLocaleTimeString("en-US", { hour: "numeric", minute: "2-digit" }) : "";
}

export const MIN_FIT = 0.7;
export const MAX_TRAIL_ROWS = 4;

interface FitBox {
  scrollHeight: number;
  clientHeight: number;
  style: { setProperty(name: string, value: string): void };
}

/**
 * Shrink the type just enough to keep a long call on one page. All type is relative to the paper's width,
 * so a factor measured at preview size holds at print size too.
 */
export function fitToPage(page: FitBox): number {
  let fit = 1;
  page.style.setProperty("--fit", "1");
  while (fit > MIN_FIT && page.scrollHeight > page.clientHeight) {
    fit = Math.round((fit - 0.02) * 100) / 100;
    page.style.setProperty("--fit", String(fit));
  }
  return fit;
}

/** A long call keeps Rev 1 and the latest two revisions on the sheet; the rest stay in the case record. */
export function shownTrail(trail: TrailRow[]): (TrailRow | { omitted: string })[] {
  if (trail.length <= MAX_TRAIL_ROWS) return trail;
  const latest = trail.slice(-2);
  return [trail[0], { omitted: `Rev ${trail[1].revision}–${latest[0].revision - 1} are in the case record` }, ...latest];
}

interface SheetProps {
  brief: SbarBrief;
  preparedAt?: Date;
  stamp?: "Prepared" | "Printed";
}

export function IntakeSheet({ brief: b, preparedAt, stamp = "Prepared" }: SheetProps) {
  const when = sheetStamp(preparedAt ?? new Date());
  const pageRef = useRef<HTMLDivElement>(null);
  const content = JSON.stringify(b); // the brief is rebuilt on every console tick; refit only when it changes
  useLayoutEffect(() => {
    const page = pageRef.current;
    if (!page) return;
    fitToPage(page);
    let current = true;
    void document.fonts?.ready.then(() => current && fitToPage(page));
    return () => {
      current = false;
    };
  }, [content]);
  const section = (key: SbarKey) => b.sections.find((s) => s.key === key)!;
  const [caseId] = b.caseLine.split(" · ");
  const head = (key: SbarKey) => (
    <h2 className="ip-key">
      <span aria-hidden>{key}</span>
      {section(key).label}
    </h2>
  );
  return (
    <article className="ip-paper" aria-label="Veterinary ER SBAR intake sheet">
      <div className="ip-page" ref={pageRef}>
        <header className="ip-head">
          <div>
            <p className="ip-kicker">Pawline · Vet ER handoff (SBAR)</p>
            <h1>Veterinary ER intake sheet</h1>
          </div>
          <p className="ip-case">
            <strong>{caseId}</strong>
            <span>
              {stamp} {when}
            </span>
          </p>
        </header>

        <section className={`ip-acuity ip-${b.acuity.code.toLowerCase()}`} aria-label="Acuity">
          <p className="ip-code">
            <strong>{b.acuity.code}</strong>
            <span>
              {b.acuity.label} · {b.acuity.priority}
            </span>
          </p>
          <p className="ip-reason">{b.acuity.reason}</p>
          <p className="ip-eta">
            <strong>{b.arrival.eta}</strong>
            <span>{b.arrival.detail}</span>
          </p>
        </section>

        <dl className="ip-patient">
          <div>
            <dt>Patient</dt>
            <dd>{b.patient.name}</dd>
          </div>
          <div>
            <dt>Species and signalment</dt>
            <dd>{b.patient.signalment}</dd>
          </div>
          <div>
            <dt>Weight</dt>
            <dd className="ip-weight">{b.patient.weight}</dd>
          </div>
        </dl>

        <ul className="ip-flags" aria-label="Safety flags">
          {b.flags.map((f) => (
            <li key={f}>{f}</li>
          ))}
        </ul>

        <section className="ip-row">
          {head("S")}
          <div>
            {/* The first Situation line is the patient's identity, already in the strip above. */}
            {section("S").lines.slice(1).map((l) => (
              <p key={l}>{l}</p>
            ))}
          </div>
        </section>
        <section className="ip-row">
          {head("B")}
          <div>
            {section("B").lines.map((l) => (
              <p key={l}>{l}</p>
            ))}
          </div>
        </section>
        <section className="ip-row">
          {head("A")}
          <div className="ip-toxin">
            <h3>{b.toxin.heading}</h3>
            <p className="ip-headline">{b.toxin.headline}</p>
            {b.toxin.lines.map((l) => (
              <p key={l}>{l}</p>
            ))}
            {b.toxin.citations.map((c) => (
              <p key={c} className="ip-cite">
                {c}
              </p>
            ))}
          </div>
        </section>
        <section className="ip-row">
          {head("R")}
          <div>
            {b.plan.length > 0 && (
              <ol className="ip-plan">
                {b.plan.map((l) => (
                  <li key={l}>{l}</li>
                ))}
              </ol>
            )}
            <p className="ip-destination">{b.arrival.destination}</p>
            <p>{b.arrival.transfer}</p>
          </div>
        </section>

        <section className="ip-block">
          <h2>Revision trail</h2>
          <table className="ip-trail">
            <thead>
              <tr>
                <th scope="col">Rev</th>
                <th scope="col">Exposure</th>
                <th scope="col">Triage</th>
                <th scope="col">What changed</th>
              </tr>
            </thead>
            <tbody>
              {shownTrail(b.trail).map((r) =>
                "omitted" in r ? (
                  <tr key="omitted">
                    <td colSpan={4}>{r.omitted}</td>
                  </tr>
                ) : (
                <tr key={r.revision}>
                  <td>
                    <strong>Rev {r.revision}</strong> <span>{trailTime(r.at)}</span>
                  </td>
                  <td>{r.exposure}</td>
                  <td>
                    {r.triage}
                    {r.bay && <span className="ip-nowrap"> · sim. bay {r.bay}</span>}
                  </td>
                  <td>{r.change}</td>
                </tr>
                ),
              )}
            </tbody>
          </table>
        </section>

        <section className="ip-block">
          <h2>Owner safety checklist</h2>
          <div className="ip-check">
            {b.checklist.do.length > 0 && (
              <div>
                <h3 className="ip-do">Do</h3>
                <ul>
                  {b.checklist.do.map((l) => (
                    <li key={l}>{l}</li>
                  ))}
                </ul>
              </div>
            )}
            <div>
              <h3 className="ip-dont">Don't</h3>
              <ul>
                {b.checklist.dont.map((l) => (
                  <li key={l}>{l}</li>
                ))}
              </ul>
            </div>
          </div>
        </section>

        <p className="ip-sign" aria-label="Clinic intake sign-off">
          <span>Received by</span>
          <span>Arrival time</span>
          <span>Weight on scale</span>
          <span>Treatment started</span>
        </p>
        <footer className="ip-foot">
          {b.footer} {stamp} {when}.
          {b.voiceLatency && <div className="ip-voice-latency">{b.voiceLatency}</div>}
        </footer>
      </div>
    </article>
  );
}

interface PreviewProps {
  brief: SbarBrief;
  onClose: () => void;
  onPrint: () => void;
  copy?: (text: string) => Promise<boolean>;
}

/** Full-screen white-paper preview. Escape, the backdrop or "Close preview" dismiss it. */
export function SheetPreview({ brief, onClose, onPrint, copy }: PreviewProps) {
  const closeRef = useRef<HTMLButtonElement>(null);
  const [saved, setSaved] = useState<string | null>(null);
  // The console re-renders ten times a second: keep the latest callback without re-running the focus effect.
  const close = useRef(onClose);
  close.current = onClose;
  useEffect(() => {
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
  }, []);
  return (
    <div className="sheet-overlay" role="dialog" aria-modal="true" aria-labelledby="sheet-title" onClick={() => close.current()}>
      <div className="sheet-stage" onClick={(e) => e.stopPropagation()}>
        <IntakeSheet brief={brief} />
        <aside className="sheet-side">
          <h2 id="sheet-title">ER SBAR intake sheet</h2>
          <p>
            One page for the receiving veterinarian. {brief.caseLine}. Prints on Letter or A4 exactly as shown.
          </p>
          <SbarActions brief={brief} onPrint={onPrint} copy={copy} printLabel="Print Intake Sheet">
            <button type="button" className="btn btn-mini" onClick={() => setSaved(downloadSbar(brief))}>
              Export SBAR (.md)
            </button>
          </SbarActions>
          {saved && (
            <p className="sheet-saved" role="status">
              Saved {saved}, without phone numbers, Twilio SIDs, tokens or the owner's name.
            </p>
          )}
          <button type="button" ref={closeRef} className="btn btn-soft" onClick={() => close.current()}>
            Close preview
          </button>
        </aside>
      </div>
    </div>
  );
}

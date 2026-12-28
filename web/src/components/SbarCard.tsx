import { useEffect, useRef, useState } from "react";
import { TIER_TONE } from "../lib/meter";
import { formatSbarText, type SbarBrief } from "../lib/sbar";
import { CheckIcon } from "./VoiceLine";

export const COPY_CONFIRM_MS = 1500;

/** Clipboard API with a textarea fallback for non-secure origins (plain http on a LAN demo box). */
export async function copyText(text: string): Promise<boolean> {
  try {
    if (typeof navigator !== "undefined" && navigator.clipboard?.writeText) {
      await navigator.clipboard.writeText(text);
      return true;
    }
  } catch {
    /* fall through to the legacy path */
  }
  if (typeof document === "undefined") return false;
  const ta = document.createElement("textarea");
  ta.value = text;
  ta.setAttribute("readonly", "");
  ta.style.position = "fixed";
  ta.style.opacity = "0";
  document.body.appendChild(ta);
  ta.select();
  let ok = false;
  try {
    ok = document.execCommand("copy");
  } catch {
    ok = false;
  }
  ta.remove();
  return ok;
}

interface ActionProps {
  brief: SbarBrief | null;
  onPrint: () => void;
  copy?: (text: string) => Promise<boolean>;
}

export function SbarActions({ brief, onPrint, copy = copyText }: ActionProps) {
  const [copied, setCopied] = useState(false);
  const timer = useRef<number | null>(null);
  useEffect(() => () => {
    if (timer.current !== null) window.clearTimeout(timer.current);
  }, []);
  const onCopy = async () => {
    if (!brief) return;
    if (!(await copy(formatSbarText(brief)))) return;
    setCopied(true);
    if (timer.current !== null) window.clearTimeout(timer.current);
    timer.current = window.setTimeout(() => setCopied(false), COPY_CONFIRM_MS);
  };
  return (
    <div className="sbar-actions">
      <button className={`btn btn-mini${copied ? " btn-mini-done" : ""}`} onClick={onCopy} disabled={!brief} aria-live="polite">
        {copied ? (
          <>
            <CheckIcon /> Copied
          </>
        ) : (
          "Copy SBAR Brief"
        )}
      </button>
      <button className="btn btn-mini" onClick={onPrint} disabled={!brief}>
        Print Vet Handoff
      </button>
    </div>
  );
}

export function SbarSheet({ brief }: { brief: SbarBrief }) {
  return (
    <article className="sbar" aria-label="SBAR brief for the ER veterinarian">
      <p className="sbar-case">
        <span className={`sbar-dot tone-${TIER_TONE[brief.tier]}`} aria-hidden />
        {brief.caseLine}
      </p>
      {/* Contraindications and allergies first: the card scrolls, and these must never start below the fold. */}
      <ul className="sbar-flags" aria-label="Safety flags">
        {brief.flags.map((f) => (
          <li key={f}>{f}</li>
        ))}
      </ul>
      <dl className="sbar-grid">
        {brief.sections.map((s) => (
          <div className="sbar-row" key={s.key}>
            <dt>
              <span className="sbar-key">{s.key}</span>
              <span className="sbar-label">{s.label}</span>
            </dt>
            <dd>
              {s.lines.map((l) => (
                <p key={l}>{l}</p>
              ))}
              {s.notes?.map((n) => (
                <p key={n} className="sbar-note">
                  {n}
                </p>
              ))}
            </dd>
          </div>
        ))}
      </dl>
    </article>
  );
}

/** Print-only clinical sheet. Rendered outside `.app`; `@media print` hides the console and shows this. */
export function PrintSheet({ brief, printedAt }: { brief: SbarBrief | null; printedAt?: Date }) {
  if (!brief) return null;
  const when = (printedAt ?? new Date()).toLocaleString("en-US", { dateStyle: "medium", timeStyle: "short" });
  return (
    <article className="print-sheet">
      <header className="ps-head">
        <p className="ps-brand">Pawline · 24/7 pet poison line</p>
        <h1>Vet ER handoff (SBAR)</h1>
        <p className="ps-case">{brief.caseLine}</p>
      </header>
      <section className="ps-section ps-flags">
        <h2>Safety flags</h2>
        <ul>
          {brief.flags.map((f) => (
            <li key={f}>{f}</li>
          ))}
        </ul>
      </section>
      {brief.sections.map((s) => (
        <section className="ps-section" key={s.key}>
          <h2>
            <span className="ps-key">{s.key}</span> {s.label}
          </h2>
          <ul>
            {s.lines.map((l) => (
              <li key={l}>{l}</li>
            ))}
            {s.notes?.map((n) => (
              <li key={n} className="ps-note">
                {n}
              </li>
            ))}
          </ul>
        </section>
      ))}
      <footer className="ps-foot">
        {brief.footer} Printed {when}.
      </footer>
    </article>
  );
}

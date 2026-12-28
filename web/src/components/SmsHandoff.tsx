import type { SbarBrief } from "../lib/sbar";
import type { Handoff, SmsCard } from "../lib/types";
import { SbarActions, SbarSheet } from "./SbarCard";

interface Props {
  sms: SmsCard[];
  handoff: Handoff | null;
  sbar?: SbarBrief | null;
  onPrint?: () => void;
  onOpenSheet?: () => void;
  copy?: (text: string) => Promise<boolean>;
}

function clock(at: number): string {
  if (!at) return "Now";
  const d = new Date(at * 1000);
  return d.toLocaleTimeString("en-US", { hour: "numeric", minute: "2-digit" });
}

export function smsStatusText(card: SmsCard): string {
  if (card.status === "sent") return `Delivered${card.to ? ` to ${card.to}` : ""}`;
  if (card.status === "failed") return "Not delivered · Twilio error";
  return "Preview · Twilio SMS not configured";
}

export function SmsHandoff({ sms, handoff, sbar = null, onPrint = () => window.print(), onOpenSheet, copy }: Props) {
  const card = sms.at(-1) ?? null;
  return (
    <div className="handoff-grid">
      <section className="sms" aria-label="Owner SMS care card">
        <div className="section-head">
          <h2>Owner SMS care card</h2>
          <span className="section-sub">{card ? `Rev ${card.revision} · ${sms.length} ${sms.length === 1 ? "text" : "texts"}` : "Per revision"}</span>
        </div>
        <div className="phone" aria-label="Phone message preview">
          <div className="phone-notch" aria-hidden />
          <div className="phone-status" aria-hidden>
            <span className="num">9:41</span>
            <span className="phone-icons">
              <i />
              <i />
              <i />
            </span>
          </div>
          <div className="phone-head">
            <span className="phone-avatar" aria-hidden>
              <svg viewBox="0 0 24 24" width="16" height="16">
                <path d="M12 6v12M6 12h12" stroke="#fff" strokeWidth="2.6" strokeLinecap="round" />
              </svg>
            </span>
            <span className="phone-from">Pawline</span>
            <span className="phone-kind">Text message</span>
          </div>
          <div className="phone-thread">
            {card ? (
              <>
                <p className="phone-time">Today {clock(card.at)}</p>
                <div className="bubble">{card.body}</div>
                <p className={`phone-receipt${card.status === "failed" ? " t-crit" : ""}`}>{smsStatusText(card)}</p>
              </>
            ) : (
              <p className="phone-empty">
                The owner gets the case ID, the exact mg/kg for the ER triage nurse, the clinic address and what not to do on the way.
              </p>
            )}
          </div>
        </div>
      </section>

      <section className={`whisper-card${handoff ? " handoff-on" : ""}`} aria-label="Vet ER handoff">
        <div className="section-head handoff-head">
          <h2>Vet ER handoff</h2>
          {handoff ? <span className="soft-pill tone-critical">{handoff.status === "bridging" ? "Bridging now" : handoff.status}</span> : <span className="section-sub">SBAR · warm transfer</span>}
          <SbarActions brief={sbar} onPrint={onPrint} copy={copy} />
        </div>
        <div className="whisper-body">
          {sbar ? (
            <SbarSheet brief={sbar} onOpen={onOpenSheet} />
          ) : (
            <p className="empty sbar-empty">Once the dose is calculated, the SBAR brief for the ER vet appears here: weight, mg/kg with its threshold source, Rev 1 → Rev 2 changes, safety flags and the clinic ETA.</p>
          )}
          <h3 className="whisper-title">On-call ER vet briefing</h3>
          <ol className="flow">
            <li className={handoff ? "done" : ""}>
              <span className="flow-n">1</span>
              <span>
                Relay ends with handoff data, Twilio runs <code>{`<Connect action="${handoff?.connectAction ?? "/twiml/handoff"}">`}</code>
              </span>
            </li>
            <li className={handoff ? "done" : ""}>
              <span className="flow-n">2</span>
              <span>
                Pawline dials the vet with <code>{`<Dial><Number url="/twiml/whisper">`}</code>
                {handoff ? ` · ${handoff.vetLine}` : ""}
              </span>
            </li>
            <li className={handoff ? "done" : ""}>
              <span className="flow-n">3</span>
              <span>The vet hears this briefing privately, then the owner is bridged in</span>
            </li>
          </ol>
          {handoff ? (
            <figure className="whisper">
              <figcaption>Spoken to the vet before bridging</figcaption>
              <blockquote>{handoff.whisper}</blockquote>
            </figure>
          ) : (
            <p className="empty">
              Seizures, collapse, shaking, a lily in a cat or any critical tier hands the call to the on-call vet. The vet hears a private briefing before the owner joins.
            </p>
          )}
        </div>
      </section>
    </div>
  );
}

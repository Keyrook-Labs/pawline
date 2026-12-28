import type { Handoff, SmsCard } from "../lib/types";

interface Props {
  sms: SmsCard[];
  handoff: Handoff | null;
}

export function CareCards({ sms, handoff }: Props) {
  const card = sms.at(-1) ?? null;
  return (
    <div className="care">
      <section className="card sms" aria-label="SMS care card">
        <header className="card-head">
          <h2>SMS Care Card</h2>
          <span className="card-sub mono">
            {card ? `REV ${card.revision} · ${sms.length} sent` : "send_sms_care_card"}
          </span>
          {card && (
            <span className={`chip ${card.status === "sent" ? "chip-ok" : card.status === "failed" ? "chip-crit" : ""}`}>
              {card.status === "sent" ? `SENT ${card.to ?? ""}` : card.status === "failed" ? "FAILED" : "PREVIEW"}
            </span>
          )}
        </header>
        {card ? (
          <pre className="sms-body mono">{card.body}</pre>
        ) : (
          <p className="empty">
            Case ID, exact mg/kg for the ER triage nurse, clinic address and what not to do en route. Sent by Twilio SMS
            when configured; previewed here otherwise.
          </p>
        )}
      </section>

      <section className={`card handoff${handoff ? " handoff-on" : ""}`} aria-label="ER handoff briefing">
        <header className="card-head">
          <h2>ER-DVM Handoff</h2>
          <span className="card-sub mono">{handoff ? "warm transfer" : "escalate_er_vet_handoff"}</span>
          {handoff && <span className="chip chip-crit">WHISPER</span>}
        </header>
        {handoff ? (
          <>
            <p className="handoff-line mono">
              end → &lt;Connect action&gt; → &lt;Dial&gt;&lt;Number url=/twiml/whisper&gt; · {handoff.vetLine}
            </p>
            <p className="whisper">{handoff.whisper}</p>
          </>
        ) : (
          <p className="empty">
            Seizures, collapse, shaking, a lily in a cat or any CRITICAL_ER tier ends the relay with handoffData. The
            on-call DVM hears a private briefing before the owner is bridged.
          </p>
        )}
      </section>
    </div>
  );
}

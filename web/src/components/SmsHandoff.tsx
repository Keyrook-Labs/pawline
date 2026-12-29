import type { SbarBrief } from "../lib/sbar";
import { transferLabel, transferPhase, vetControls, type VetAction } from "../lib/transfer";
import type { Handoff, SmsCard } from "../lib/types";
import { SbarActions, SbarSheet } from "./SbarCard";

interface Props {
  sms: SmsCard[];
  handoff: Handoff | null;
  sbar?: SbarBrief | null;
  onPrint?: () => void;
  onOpenSheet?: () => void;
  copy?: (text: string) => Promise<boolean>;
  /** Simulator calls get buttons that play the vet; phone calls never do. */
  mode?: string;
  onVet?: (action: VetAction) => void;
  vetBusy?: boolean;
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

const EVENT_LABEL: Record<string, string> = {
  bridging: "Dialing vet",
  whispering: "Vet answered",
  vet_accepted: "Pressed 1",
  completed: "Completed",
  vet_declined: "Declined",
  no_answer: "No answer",
  busy: "Busy",
  failed: "Failed",
  canceled: "Canceled",
};

const eventTime = (at: number) =>
  new Date(at * 1000).toLocaleTimeString("en-US", { hour: "numeric", minute: "2-digit", second: "2-digit" });

function TransferFlow({ handoff, mode, onVet, busy }: { handoff: Handoff | null; mode?: string; onVet?: (a: VetAction) => void; busy?: boolean }) {
  const phase = handoff ? transferPhase(handoff.status) : null;
  const answered = !!handoff?.events?.some((e) => e.status === "whispering") || phase === "accepted" || phase === "connected";
  const controls = onVet ? vetControls(mode, handoff) : [];
  return (
    <>
      <h3 className="whisper-title">On-call ER vet briefing</h3>
      {handoff && (
        <div className={`transfer-state transfer-${phase}`}>
          <p className="transfer-state-label">{transferLabel(handoff)}</p>
          {(phase === "accepted" || phase === "connected") && handoff.acceptedRevision != null && (
            <p className="transfer-state-note">
              Accepted Rev {handoff.acceptedRevision}
              {handoff.revisionMatched ? " · matches the case on screen" : " · the case changed after the briefing"}
            </p>
          )}
          {!!handoff.events?.length && (
            <ol className="transfer-events num" aria-label="Transfer timeline">
              {handoff.events.map((e) => (
                <li key={`${e.status}-${e.at}`}>
                  {EVENT_LABEL[e.status] ?? e.status} <time>{eventTime(e.at)}</time>
                </li>
              ))}
            </ol>
          )}
          {controls.length > 0 && (
            <div className="transfer-controls" aria-label="Simulated vet">
              <span className="transfer-sim">Simulated vet</span>
              {controls.map((c) => (
                <button key={c.action} type="button" className="btn btn-mini" disabled={busy} onClick={() => onVet!(c.action)}>
                  {c.label}
                </button>
              ))}
            </div>
          )}
        </div>
      )}
      {handoff && (
        <figure className="whisper">
          <figcaption>Spoken to the vet before bridging</figcaption>
          <blockquote>{handoff.whisper}</blockquote>
        </figure>
      )}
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
            Pawline dials the vet with <code>{`<Dial action="/twilio/dial-status">`}</code>
            {handoff ? ` · ${handoff.vetLine}` : ""}
          </span>
        </li>
        <li className={answered ? "done" : ""}>
          <span className="flow-n">3</span>
          <span>
            <code>{`<Number url="/twilio/vet-whisper">`}</code> whispers the SBAR inside <code>{`<Gather numDigits="1">`}</code>
          </span>
        </li>
        <li className={phase === "connected" ? "done" : phase === "failed" ? "missed" : ""}>
          <span className="flow-n">4</span>
          <span>
            {phase === "failed"
              ? "Not accepted: the owner hears where to go and ASPCA Poison Control"
              : "The vet presses 1, then the owner is bridged in. Silence or voicemail never bridges."}
          </span>
        </li>
      </ol>
      {!handoff && (
        <p className="empty">
          Seizures, collapse, breathing trouble, a lily in a cat or any critical tier hands the call to the on-call vet. The vet
          hears a private briefing and presses 1 to accept.
        </p>
      )}
    </>
  );
}

export function SmsHandoff({ sms, handoff, sbar = null, onPrint = () => window.print(), onOpenSheet, copy, mode, onVet, vetBusy }: Props) {
  const card = sms.at(-1) ?? null;
  const brief = sbar ? (
    <SbarSheet brief={sbar} onOpen={onOpenSheet} />
  ) : (
    <p className="empty sbar-empty">
      {handoff
        ? "No dose was calculated: the red flag went to the vet first."
        : "Once the dose is calculated, the SBAR brief for the ER vet appears here: weight, mg/kg with its threshold source, Rev 1 → Rev 2 changes, safety flags and the clinic ETA."}
    </p>
  );
  const flow = <TransferFlow handoff={handoff} mode={mode} onVet={onVet} busy={vetBusy} />;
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
                {handoff
                  ? "No care card yet: the red flag went to the vet first. The vet takes it from here."
                  : "The owner gets the case ID, the exact mg/kg for the ER triage nurse, the clinic address and what not to do on the way."}
              </p>
            )}
          </div>
        </div>
      </section>

      <section className={`whisper-card${handoff ? " handoff-on" : ""}`} aria-label="Vet ER handoff">
        <div className="section-head handoff-head">
          <h2>Vet ER handoff</h2>
          {handoff ? (
            <span className={`soft-pill tone-${transferPhase(handoff.status) === "connected" ? "safe" : transferPhase(handoff.status) === "accepted" ? "warn" : "critical"}`}>
              {transferPhase(handoff.status) === "connected"
                ? "Bridge confirmed"
                : transferPhase(handoff.status) === "accepted"
                  ? "Vet accepted · bridging"
                  : transferPhase(handoff.status) === "failed"
                    ? "Not connected"
                    : "Bridging"}
            </span>
          ) : (
            <span className="section-sub">SBAR · press-1 transfer</span>
          )}
          <SbarActions brief={sbar} onPrint={onPrint} copy={copy} />
        </div>
        {/* A transfer in progress leads; before one, the SBAR does. */}
        <div className="whisper-body">
          {handoff ? (
            <>
              {flow}
              {brief}
            </>
          ) : (
            <>
              {brief}
              {flow}
            </>
          )}
        </div>
      </section>
    </div>
  );
}

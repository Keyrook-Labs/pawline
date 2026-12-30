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

const BRIDGE_STAGES = [
  { label: "Relay", icon: "M2 12h4l3-6 4 12 3-6h6" },
  { label: "Dial ER", icon: "M6 3H3v3a15 15 0 0 0 15 15h3v-5l-5-2-2 3a12 12 0 0 1-7-7l3-2-2-5H6zM15 4a6 6 0 0 1 5 5M15 8a2 2 0 0 1 1 1" },
  { label: "Whisper SBAR", icon: "M4 7v10m4-13v16m4-12v8m4-10v12m4-8v4" },
  { label: "Press-1 Bridge", icon: "M8 3h8a4 4 0 0 1 4 4v10a4 4 0 0 1-4 4H8a4 4 0 0 1-4-4V7a4 4 0 0 1 4-4zm2 7 2-2v8m-2 0h4" },
];

function TransferFlow({ handoff, mode, onVet, busy }: { handoff: Handoff | null; mode?: string; onVet?: (a: VetAction) => void; busy?: boolean }) {
  const phase = handoff ? transferPhase(handoff.status) : null;
  const vetAnswered = handoff?.events?.some((e) => e.status === "whispering");
  const reachedPressOne = handoff?.status === "vet_declined" ||
    (handoff?.status === "no_answer" && vetAnswered) ||
    handoff?.events?.some((e) => e.status === "vet_accepted");
  let stage = 0;
  if (phase === "connected") stage = BRIDGE_STAGES.length;
  else if (phase === "accepted" || (phase === "failed" && reachedPressOne)) stage = 3;
  else if (handoff?.status === "whispering" || (phase === "failed" && vetAnswered)) stage = 2;
  else if (handoff) stage = 1;
  const controls = onVet ? vetControls(mode, handoff) : [];
  return (
    <div className="transfer-flow">
      {handoff && (
        <details className="whisper">
          <summary>
            <h3 className="whisper-title">
              <svg className="whisper-wave" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" aria-hidden>
                <path d={BRIDGE_STAGES[2].icon} />
              </svg>
              <span>On-call ER vet briefing <small>Spoken to the vet before bridging</small></span>
            </h3>
          </summary>
          <blockquote>{handoff.whisper}</blockquote>
        </details>
      )}
      <ol className="bridge-steps" aria-label="ER transfer stages">
        {BRIDGE_STAGES.map(({ label, icon }, i) => {
          const state = i < stage ? "done" : i !== stage || !handoff ? "waiting" : phase === "failed" ? "missed" : "active";
          return (
            <li key={label} className={`bridge-step ${state}`} aria-current={state === "active" ? "step" : undefined}>
              <span className="bridge-node" aria-hidden>
                <svg className="bridge-icon" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.6" strokeLinecap="round" strokeLinejoin="round">
                  <path d={icon} />
                </svg>
                {state !== "waiting" && (
                  <span className="bridge-mark">
                    <svg viewBox="0 0 12 12" fill="none" stroke="currentColor" strokeWidth="1.6" strokeLinecap="round">
                      {state === "active" ? <circle cx="6" cy="6" r="2" fill="currentColor" stroke="none" /> : <path d={state === "done" ? "m3 6 2 2 4-4" : "m4 4 4 4m0-4L4 8"} />}
                    </svg>
                  </span>
                )}
              </span>
              <span>{label}</span>
              <span className="sr-only"> · {state === "done" ? "Complete" : state === "missed" ? "Failed" : state === "active" ? "In progress" : "Waiting"}</span>
            </li>
          );
        })}
      </ol>
      {handoff && (
        <div className="transfer-meta">
          <p className={`soft-pill transfer-${phase}`} role="status">
            <span className="transfer-dot" aria-hidden />
            {handoff.status === "bridging" ? "Dialing ER" : handoff.status === "whispering" ? "Reading SBAR" : transferLabel(handoff)}
          </p>
          {(phase === "accepted" || phase === "connected") && handoff.acceptedRevision != null && (
            <p className="transfer-state-note">
              Accepted Rev {handoff.acceptedRevision}
              {handoff.revisionMatched ? " · matches the case on screen" : " · the case changed after the briefing"}
            </p>
          )}
          {phase === "failed" && <p className="transfer-state-note">Caller fallback · nearest ER and ASPCA Poison Control</p>}
        </div>
      )}
      {controls.length > 0 && (
        <div className="transfer-controls" aria-label="Simulated vet">
          <span className="transfer-sim">Simulated vet</span>
          {controls.map((c) => (
            <button key={c.action} type="button" className="btn btn-mini" disabled={busy} onClick={() => onVet?.(c.action)}>
              {c.label}
            </button>
          ))}
        </div>
      )}
      <details className="transfer-details">
        <summary>Twilio call details</summary>
        {(handoff?.status === "bridging" || handoff?.status === "whispering") && <p className="transfer-state-note">{transferLabel(handoff)}</p>}
        <div className="transfer-twiml">
          <code>{`<Connect action="${handoff?.connectAction ?? "/twiml/handoff"}">`}</code>
          <code>{`<Dial action="/twilio/dial-status">`}</code>
          <code>{`<Number url="/twilio/vet-whisper">`}</code>
          <code>{`<Gather numDigits="1">`}</code>
        </div>
        {handoff?.vetLine && <p className="transfer-state-note">ER line · {handoff.vetLine}</p>}
        {!!handoff?.events?.length && (
          <ol className="transfer-events num" aria-label="Transfer timeline">
            {handoff.events.map((e) => (
              <li key={`${e.status}-${e.at}`}>
                {EVENT_LABEL[e.status] ?? e.status} <time>{eventTime(e.at)}</time>
              </li>
            ))}
          </ol>
        )}
      </details>
    </div>
  );
}

export function SmsHandoff({ sms, handoff, sbar = null, onPrint = () => window.print(), onOpenSheet, copy, mode, onVet, vetBusy }: Props) {
  const card = sms.at(-1) ?? null;
  const brief = sbar ? (
    <SbarSheet brief={sbar} onOpen={onOpenSheet} />
  ) : (
    <p className="empty sbar-empty">
      {handoff
        ? "Red-flag transfer · SBAR in the vet briefing"
        : "After assessment, the SBAR brief for the ER vet appears here."}
    </p>
  );
  const flow = <TransferFlow handoff={handoff} mode={mode} onVet={onVet} busy={vetBusy} />;
  return (
    <div className="handoff-grid">
      <section className="sms" aria-label="Owner SMS care card">
        <div className="section-head">
          <h2>Owner SMS care card</h2>
          {card && (
            <span className="section-sub" title={`${sms.length} ${sms.length === 1 ? "text" : "texts"}`}>
              Rev {card.revision}<span className="sr-only"> · {sms.length} {sms.length === 1 ? "text" : "texts"}</span>
            </span>
          )}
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
              <div className="phone-empty">
                <svg viewBox="0 0 24 24" width="30" height="30" fill="none" stroke="currentColor" strokeWidth="1.5" strokeLinecap="round" aria-hidden>
                  <path d="M6 18H4V5h16v13h-9l-5 3v-3zm2-8h8m-8 4h5" strokeLinejoin="round" />
                </svg>
                <strong>No care card yet</strong>
                <span>{handoff ? "Red flag sent to the vet" : "Awaiting a triage case"}</span>
              </div>
            )}
          </div>
        </div>
      </section>

      <section className={`whisper-card${handoff ? " handoff-on" : ""}`} aria-label="Vet ER handoff">
        <div className="section-head handoff-head">
          <h2>Vet ER handoff</h2>
          {!handoff && <span className="soft-pill tone-idle">Standing by</span>}
          <SbarActions brief={sbar} onPrint={onPrint} copy={copy} />
        </div>
        <div className="whisper-body">
          {flow}
          {brief}
        </div>
      </section>
    </div>
  );
}

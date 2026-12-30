import { useEffect, useRef, useState, type FormEvent } from "react";
import { langLabel } from "../lib/format";
import type { SpeakerProgress } from "../lib/speech";
import type { TranscriptEntry } from "../lib/types";

interface Props {
  entries: TranscriptEntry[];
  partialPrompt: string | null;
  progress: SpeakerProgress;
  language: string;
  canSend: boolean;
  onSend: (text: string) => void;
  inputRef?: React.RefObject<HTMLInputElement | null>;
  emptyText?: string;
}

function AgentText({ e, progress, live }: { e: TranscriptEntry; progress: SpeakerProgress; live: boolean }) {
  if (e.rolledBack !== null && e.rolledBack !== undefined) {
    return (
      <p className="msg-text">
        {e.spoken}
        {e.rolledBack && (
          <>
            {" "}
            <del className="rolled" title="Rolled back: the caller never heard this">
              {e.rolledBack}
            </del>
          </>
        )}
      </p>
    );
  }
  if (live && progress.speaking && progress.text === e.text) {
    const n = progress.spokenChars;
    return (
      <p className="msg-text">
        {e.text.slice(0, n)}
        <span className="unspoken">{e.text.slice(n)}</span>
      </p>
    );
  }
  return <p className="msg-text">{e.text}</p>;
}

const EMPTY_TEXT = "Answer the line. Caller speech, keypad tones and Pawline's replies appear here. A barge-in strikes through what the caller never heard.";

export function Transcript({ entries, partialPrompt, progress, language, canSend, onSend, inputRef, emptyText = EMPTY_TEXT }: Props) {
  const listRef = useRef<HTMLOListElement>(null);
  const [draft, setDraft] = useState("");
  const lastAgentId = [...entries].reverse().find((e) => e.role === "agent")?.id;

  useEffect(() => {
    const el = listRef.current;
    if (el) el.scrollTop = el.scrollHeight;
  }, [entries.length, progress.spokenChars]);

  const submit = (ev: FormEvent) => {
    ev.preventDefault();
    const text = draft.trim();
    if (!text) return;
    onSend(text);
    setDraft("");
  };

  return (
    <section className="transcript" aria-label="Live bilingual transcript">
      <div className="section-head">
        <h2>Live transcript</h2>
        <span className="section-sub">English ⇄ Spanish · now {langLabel(language)}</span>
        {partialPrompt && (
          <span className="partial-caption" title={partialPrompt}>
            <strong>Caller speaking…</strong> “{partialPrompt}”
          </span>
        )}
      </div>
      <ol className="t-list" ref={listRef}>
        {entries.length === 0 && <li className="empty">{emptyText}</li>}
        {entries.map((e) =>
          e.role === "system" ? (
            <li key={e.id} className="t-sys">
              {e.text}
            </li>
          ) : (
            <li key={e.id} className={`msg msg-${e.role}${e.kind === "dtmf" ? " msg-dtmf" : ""}`}>
              <div className="msg-meta">
                <span className="msg-who">{e.role === "agent" ? "Pawline" : e.kind === "dtmf" ? "Caller · keypad" : "Caller"}</span>
                <span className="lang-tag">{langLabel(e.lang)}</span>
                {e.interruptedAtMs != null && <span className="cut">Cut in at {(e.interruptedAtMs / 1000).toFixed(1)}s</span>}
              </div>
              {e.role === "agent" ? <AgentText e={e} progress={progress} live={e.id === lastAgentId} /> : <p className="msg-text">{e.text}</p>}
            </li>
          ),
        )}
      </ol>
      <form className="t-input" onSubmit={submit}>
        <input
          ref={inputRef}
          value={draft}
          onChange={(ev) => setDraft(ev.target.value)}
          placeholder={canSend ? "Type what the caller says…" : "Answer the line to talk"}
          disabled={!canSend}
          aria-label="Caller utterance"
          maxLength={400}
        />
        <button type="submit" className="btn btn-send" disabled={!canSend || !draft.trim()}>
          Send
        </button>
      </form>
    </section>
  );
}

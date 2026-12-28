import { useEffect, useRef, useState, type FormEvent } from "react";
import { langLabel } from "../lib/format";
import type { SpeakerProgress } from "../lib/speech";
import type { TranscriptEntry } from "../lib/types";

interface Props {
  entries: TranscriptEntry[];
  progress: SpeakerProgress;
  language: string;
  canSend: boolean;
  onSend: (text: string) => void;
  inputRef?: React.RefObject<HTMLInputElement | null>;
}

function AgentText({ e, progress, live }: { e: TranscriptEntry; progress: SpeakerProgress; live: boolean }) {
  if (e.rolledBack !== null && e.rolledBack !== undefined) {
    return (
      <p className="t-text">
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
      <p className="t-text">
        {e.text.slice(0, n)}
        <span className="unspoken">{e.text.slice(n)}</span>
      </p>
    );
  }
  return <p className="t-text">{e.text}</p>;
}

export function Transcript({ entries, progress, language, canSend, onSend, inputRef }: Props) {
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
    <section className="card transcript" aria-label="Live bilingual transcript">
      <header className="card-head">
        <h2>Live Transcript</h2>
        <span className="card-sub mono">EN ⇄ ES · {langLabel(language)}</span>
      </header>
      <ol className="t-list" ref={listRef}>
        {entries.length === 0 && (
          <li className="empty">Answer the line. Caller speech, DTMF and agent TTS appear here; barge-in strikes through what the caller never heard.</li>
        )}
        {entries.map((e) =>
          e.role === "system" ? (
            <li key={e.id} className="t-sys mono">
              {e.text}
            </li>
          ) : (
            <li key={e.id} className={`t t-${e.role}`}>
              <div className="t-meta mono">
                <span>{e.role === "agent" ? "PAWLINE" : e.kind === "dtmf" ? "CALLER · DTMF" : "CALLER"}</span>
                <span>{langLabel(e.lang)}</span>
                {e.interruptedAtMs != null && <span className="cut">CUT IN @ {(e.interruptedAtMs / 1000).toFixed(1)}s</span>}
              </div>
              {e.role === "agent" ? <AgentText e={e} progress={progress} live={e.id === lastAgentId} /> : <p className="t-text">{e.text}</p>}
            </li>
          ),
        )}
      </ol>
      <form className="t-input" onSubmit={submit}>
        <input
          ref={inputRef}
          value={draft}
          onChange={(ev) => setDraft(ev.target.value)}
          placeholder={canSend ? "Speak as the caller (typed)…" : "Answer the line to talk"}
          disabled={!canSend}
          aria-label="Caller utterance"
          maxLength={400}
        />
        <button type="submit" className="btn btn-quiet" disabled={!canSend || !draft.trim()}>
          Send
        </button>
      </form>
    </section>
  );
}

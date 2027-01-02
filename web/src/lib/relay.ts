/**
 * Browser line simulator. It speaks the exact Twilio ConversationRelay wire protocol
 * (setup / prompt / dtmf / interrupt in; text / language / end out) against /ws/relay?sim=1,
 * so the server code path is identical to a real PSTN or WebRTC call.
 */
import { relayPath, type DemoFlag } from "./demo";
import { consoleProtocols } from "./format";
import { parseConsoleMessage } from "./snapshot";
import type { SimSpeaker } from "./speech";
import type { Snapshot } from "./types";

export interface RelayHandlers {
  onText: (token: string, last: boolean, lang: string) => void;
  onLanguage: (code: string) => void;
  onEnd: (handoffData: Record<string, unknown> | null) => void;
  onClose: () => void;
}

/** Barge-in comes first: if the agent is still talking, report what the caller heard before their input goes out. */
export function interruptIfSpeaking(speaker: Pick<SimSpeaker, "interrupt">, relay: Pick<SimRelay, "interrupt"> | null): void {
  const heard = speaker.interrupt();
  if (heard) relay?.interrupt(heard.utteranceUntilInterrupt, heard.durationUntilInterruptMs);
}

export class SimRelay {
  private ws: WebSocket | null = null;
  private cancelConnect: (() => void) | null = null;

  constructor(
    private readonly base: string,
    readonly sessionId: string,
    private readonly handlers: RelayHandlers,
    /** Guided replay (`true` = demo 1): the server isolates the session in a throwaway store. */
    readonly demo: boolean | DemoFlag = false,
  ) {}

  connect(): Promise<void> {
    return new Promise((resolve, reject) => {
      const ws = new WebSocket(`${this.base}${relayPath(this.demo)}`);
      this.ws = ws;
      this.cancelConnect = () => reject(new Error("relay connection closed"));
      ws.onopen = () => {
        if (this.ws !== ws) return;
        this.cancelConnect = null;
        this.send({
          type: "setup",
          sessionId: "VX" + this.sessionId.slice(4, 36),
          callSid: this.sessionId,
          from: "browser-sim",
          to: "pawline",
          direction: "inbound",
          customParameters: { mode: this.demo ? "demo" : "sim" },
        });
        resolve();
      };
      ws.onerror = () => reject(new Error("relay connection failed"));
      ws.onclose = () => {
        if (this.ws !== ws) return;
        this.cancelConnect?.();
        this.cancelConnect = null;
        this.ws = null;
        this.handlers.onClose();
      };
      ws.onmessage = (ev) => {
        if (this.ws !== ws) return;
        let msg: Record<string, unknown>;
        try {
          msg = JSON.parse(String(ev.data));
        } catch {
          return;
        }
        if (!msg || typeof msg !== "object") return;
        if (msg.type === "text") this.handlers.onText(String(msg.token ?? ""), msg.last === true, String(msg.lang ?? "en-US"));
        else if (msg.type === "language") this.handlers.onLanguage(String(msg.ttsLanguage ?? "en-US"));
        else if (msg.type === "end") {
          let data: Record<string, unknown> | null = null;
          if (typeof msg.handoffData === "string") {
            try {
              data = JSON.parse(msg.handoffData);
            } catch {
              data = null;
            }
          }
          this.handlers.onEnd(data);
        }
      };
    });
  }

  get open(): boolean {
    return this.ws?.readyState === WebSocket.OPEN;
  }

  send(frame: Record<string, unknown>): void {
    if (this.ws?.readyState === WebSocket.OPEN) this.ws.send(JSON.stringify(frame));
  }

  prompt(text: string, lang: string): void {
    this.send({ type: "prompt", voicePrompt: text, lang, last: true });
  }

  dtmf(digit: string): void {
    this.send({ type: "dtmf", digit });
  }

  interrupt(utteranceUntilInterrupt: string, durationUntilInterruptMs: number): void {
    this.send({ type: "interrupt", utteranceUntilInterrupt, durationUntilInterruptMs });
  }

  error(description = "Simulated STT line dropout", code = 64101): void {
    this.send({ type: "error", description, code });
  }

  silenceNudge(): void {
    this.send({ type: "info", event: "silence_timeout" });
  }

  partialPrompt(voicePrompt: string, lang = "en-US"): void {
    this.send({ type: "prompt", voicePrompt, lang, last: false });
  }

  close(): void {
    const ws = this.ws;
    this.ws = null;
    this.cancelConnect?.();
    this.cancelConnect = null;
    ws?.close();
  }
}

/** Reconnect only the read-only feed. Replaying a relay setup would create another call. */
export function openConsoleFeed(
  base: string,
  sessionId: string,
  key: string | null,
  onSnapshot: (s: Snapshot) => void,
  onStatus: (status: "open" | "waiting" | "retrying" | "closed" | "denied") => void,
): { close(): void } {
  const url = `${base}/ws/console/${encodeURIComponent(sessionId)}`;
  let socket: WebSocket | null = null;
  let retry: ReturnType<typeof setTimeout> | undefined;
  let attempts = 0;
  function connect() {
    const ws = new WebSocket(url, consoleProtocols(key));
    socket = ws;
    ws.onclose = (ev) => {
      if (socket !== ws) return;
      socket = null;
      if (ev.code === 1008) return onStatus("denied");
      if (attempts >= 3) return onStatus("closed");
      retry = setTimeout(connect, 500 * 2 ** attempts++);
      onStatus("retrying");
    };
    ws.onmessage = (ev) => {
      if (socket !== ws) return;
      const parsed = parseConsoleMessage(String(ev.data));
      if (!parsed) return;
      attempts = 0;
      if (parsed === "waiting") onStatus("waiting");
      else {
        onStatus("open");
        onSnapshot(parsed);
      }
    };
  }
  connect();
  return {
    close() {
      clearTimeout(retry);
      const ws = socket;
      socket = null;
      ws?.close();
    },
  };
}

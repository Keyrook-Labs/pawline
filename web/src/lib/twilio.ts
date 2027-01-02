/** Real WebRTC call through Twilio Voice JS SDK → TwiML App → /twiml/voice → ConversationRelay. */
import type { Call } from "@twilio/voice-sdk";

export interface TwilioCallHandle {
  hangup: () => void;
  dtmf: (digit: string) => void;
}

export async function startTwilioCall(
  signal: AbortSignal,
  onEnd: (failed: boolean) => void,
  onConnection: (connected: boolean) => void,
): Promise<TwilioCallHandle> {
  const res = await fetch("/api/twilio/token", { credentials: "same-origin", cache: "no-store", signal });
  if (!res.ok) throw new Error(`Voice token unavailable (${res.status})`);
  const { token } = await res.json();
  if (!token || typeof token !== "string") throw new Error("Voice token unavailable");
  signal.throwIfAborted();
  const { Device } = await import("@twilio/voice-sdk");
  signal.throwIfAborted();
  const device = new Device(token, { logLevel: "silent", codecPreferences: ["opus", "pcmu"] as never });
  let call: Call | undefined;
  let closed = false;
  function finish(failed = false) {
    if (closed) return;
    closed = true;
    signal.removeEventListener("abort", hangup);
    device.destroy();
    if (!signal.aborted) onEnd(failed);
  }
  function hangup() {
    finish();
  }
  signal.addEventListener("abort", hangup, { once: true });
  device.on("error", () => finish(true));
  try {
    call = await device.connect();
  } catch {
    if (!closed) {
      closed = true;
      signal.removeEventListener("abort", hangup);
      device.destroy();
    }
    throw new Error("Voice connection failed");
  }
  if (closed) {
    call.disconnect();
    throw new Error("Voice connection canceled");
  }
  call.on("disconnect", hangup);
  call.on("cancel", hangup);
  call.on("reject", () => finish(true));
  call.on("error", () => finish(true));
  call.on("reconnecting", () => { if (!closed) onConnection(false); });
  call.on("reconnected", () => { if (!closed) onConnection(true); });
  call.on("accept", () => { if (!closed) onConnection(true); });
  if (call.status() === "open") onConnection(true);
  else if (call.status() === "closed") finish(true);
  return {
    hangup,
    dtmf: (digit) => {
      if (!closed && /^[0-9*#]$/.test(digit)) call.sendDigits(digit);
    },
  };
}

/** Real WebRTC call through Twilio Voice JS SDK → TwiML App → /twiml/voice → ConversationRelay. */

export interface TwilioCallHandle {
  hangup: () => void;
}

export async function startTwilioCall(onEnd: () => void): Promise<TwilioCallHandle> {
  const res = await fetch("/api/twilio/token", { credentials: "same-origin" });
  if (!res.ok) {
    const detail = await res.json().catch(() => ({ detail: res.statusText }));
    throw new Error(`${res.status}: ${detail.detail ?? "token unavailable"}`);
  }
  const { token } = (await res.json()) as { token: string };
  const { Device } = await import("@twilio/voice-sdk");
  const device = new Device(token, { logLevel: "warn", codecPreferences: ["opus", "pcmu"] as never });
  const call = await device.connect();
  call.on("disconnect", onEnd);
  call.on("cancel", onEnd);
  call.on("error", onEnd);
  return {
    hangup: () => {
      call.disconnect();
      device.destroy();
    },
  };
}

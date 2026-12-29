/**
 * The vet-accepted transfer, as the console shows it. Mirrors server/handoff.py:
 * bridging → whispering → vet_accepted → completed, or vet_declined / no_answer / busy / failed / canceled.
 *
 * A transfer is done only once the vet has pressed 1. Ringing the vet is not a handoff.
 */
import type { Handoff } from "./types";

export type TransferPhase = "bridging" | "accepted" | "connected" | "failed";

const ACCEPTED = new Set(["vet_accepted"]);
const CONNECTED = new Set(["connected", "completed"]);
const FAILED = new Set(["vet_declined", "no_answer", "busy", "failed", "canceled"]);

export function transferPhase(status: string | null | undefined): TransferPhase {
  if (status && CONNECTED.has(status)) return "connected";
  if (status && ACCEPTED.has(status)) return "accepted";
  if (status && FAILED.has(status)) return "failed";
  return "bridging";
}

const FAILURE_LABEL: Record<string, string> = {
  vet_declined: "Vet declined",
  no_answer: "No answer from the vet",
  busy: "Vet line busy",
  failed: "Vet call failed",
  canceled: "Vet call canceled",
};

/** The one line that says where the transfer stands. */
export function transferLabel(h: Pick<Handoff, "status" | "revision">): string {
  const phase = transferPhase(h.status);
  if (phase === "failed") return `${FAILURE_LABEL[h.status] ?? "Not connected"} · owner sent to nearest ER`;
  if (h.status === "completed") return "Transfer completed · bridge confirmed";
  if (phase === "connected") return "Bridge confirmed · vet connected";
  if (phase === "accepted") return "Vet Pressed 1 · Bridging to Owner";
  return `Bridging (Whispering ${h.revision ? `Rev ${h.revision}` : "red flag"} to Vet)`;
}

/** Short call-status text for the caller line. */
export function lineText(h: Pick<Handoff, "status"> | null | undefined): string {
  if (!h) return "Bridging to ER vet";
  const phase = transferPhase(h.status);
  if (h.status === "completed") return "Transfer completed";
  if (phase === "connected") return "Vet connected";
  if (phase === "accepted") return "Vet accepted · bridging";
  return phase === "failed" ? "Vet not connected" : "Bridging to ER vet";
}

/** The caller line's status dot: amber while ringing/connecting, green once bridge confirmed, red if nobody came. */
export function lineDot(h: Pick<Handoff, "status">): "connecting" | "live" | "handoff" | "ended" {
  if (h.status === "completed") return "ended";
  const phase = transferPhase(h.status);
  return phase === "connected" ? "live" : phase === "failed" ? "handoff" : "connecting";
}

export type VetAction = "answer" | "accept" | "decline" | "no-answer" | "hangup";

/** The buttons a simulator call offers at each stage. A real phone call never offers any. */
export function vetControls(mode: string | undefined, h: Pick<Handoff, "status"> | null | undefined): { action: VetAction; label: string }[] {
  if (mode !== "sim" || !h) return [];
  const phase = transferPhase(h.status);
  if (phase === "bridging") {
    return [
      { action: "accept", label: "Vet presses 1" },
      { action: "decline", label: "Vet declines" },
      { action: "no-answer", label: "No answer" },
    ];
  }
  return h.status === "vet_accepted" ? [{ action: "hangup", label: "End transfer" }] : [];
}

/** Play the vet on a simulator call. The server runs the same state machine Twilio drives. */
export async function playVet(sessionId: string, action: VetAction, fetchFn: typeof fetch = fetch): Promise<boolean> {
  const res = await fetchFn(`/api/sessions/${encodeURIComponent(sessionId)}/sim-vet`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ action }),
  });
  return res.ok;
}

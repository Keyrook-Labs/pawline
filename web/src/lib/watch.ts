/** Watch Live Calls: which console snapshots belong to a real phone call. */
import type { Snapshot } from "./types";

/** The console feed that only ever carries Twilio calls (server/main.py `pstn`). */
export const PSTN_FEED = "pstn";

/** A browser simulator call is never shown while watching the phone line, whatever the feed sends. */
export function isPhoneCall(s: Pick<Snapshot, "mode" | "sessionId"> | null | undefined): boolean {
  return !!s && s.mode === "twilio" && !s.sessionId.startsWith("SIM-");
}

/** Status line while watching: waiting, on a call, or listening again after one. */
export function watchStatus(s: Pick<Snapshot, "status"> | null): string {
  if (!s) return "Watching live PSTN";
  return s.status === "ended" ? "Phone call ended · still watching" : "Live PSTN call";
}

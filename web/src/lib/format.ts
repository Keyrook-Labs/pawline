export const KG_PER_LB = 0.45359237;

export function lbToKg(lb: number): number {
  return Math.round(lb * KG_PER_LB * 100) / 100;
}

export function kgToLb(kg: number): number {
  return Math.round((kg / KG_PER_LB) * 10) / 10;
}

/** Ingestion clock, e.g. 15.4 min → "T+00:15". */
export function ingestionClock(minutes: number | null | undefined): string {
  if (minutes === null || minutes === undefined || !Number.isFinite(minutes)) return "T+--:--";
  const m = Math.max(0, Math.floor(minutes));
  return `T+${String(Math.floor(m / 60)).padStart(2, "0")}:${String(m % 60).padStart(2, "0")}`;
}

export function callTimer(seconds: number): string {
  const s = Math.max(0, Math.floor(seconds));
  return `${String(Math.floor(s / 60)).padStart(2, "0")}:${String(s % 60).padStart(2, "0")}`;
}

export function langLabel(code: string): string {
  return code.toLowerCase().startsWith("es") ? "ES-US" : "EN-US";
}

export function randomSessionId(): string {
  const bytes = new Uint8Array(16);
  crypto.getRandomValues(bytes);
  return "SIM-" + Array.from(bytes, (b) => b.toString(16).padStart(2, "0")).join("");
}

export function wsBase(loc: Pick<Location, "protocol" | "host"> = window.location): string {
  return `${loc.protocol === "https:" ? "wss" : "ws"}://${loc.host}`;
}

/** Subprotocol tokens must be RFC 7230 tchars; reject keys that cannot be sent safely. */
export function consoleProtocols(key: string | null | undefined): string[] {
  const k = (key ?? "").trim();
  return k && /^[A-Za-z0-9._~!#$&'*+^`|-]+$/.test(k) ? ["pawline.console", `auth.${k}`] : ["pawline.console"];
}

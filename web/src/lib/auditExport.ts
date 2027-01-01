/**
 * Client helper for downloading the server-redacted Pawline wire & audit JSON log.
 * Redaction happens server-side in `server/audit.py`; `scrubExport` checks SIDs and owner names once more here.
 */
import { scrubExport } from "./redact";
import { verifyAuditSeal, type SealVerification } from "./auditSeal";

export function auditLogUrl(sessionId: string): string {
  return `/api/sessions/${encodeURIComponent(sessionId)}/audit`;
}

export function auditFilenameFromHeader(disposition: string | null, fallbackSessionId: string): string {
  const match = disposition?.match(/filename="([^"]+)"/i);
  if (match?.[1]) return match[1].replace(/[^\w.-]/g, "_");
  const safe = scrubExport(fallbackSessionId).replace(/[^\w.-]/g, "_").slice(0, 32) || "session"; // never a CallSid
  return `pawline-audit-${safe}.json`;
}

export interface AuditDownloadResult {
  ok: boolean;
  filename?: string;
  bytes?: number;
  seal?: SealVerification;
  sha256?: string;
  sealVerified?: boolean;
  error?: string;
}

export function extractAuditSha256(rawJson: string): string | undefined {
  try {
    const parsed = JSON.parse(rawJson) as { integrity?: { canonicalSha256?: unknown } } | null;
    const digest = parsed?.integrity?.canonicalSha256;
    return typeof digest === "string" && /^[0-9a-f]{64}$/i.test(digest) ? digest : undefined;
  } catch {
    return undefined;
  }
}

export async function downloadAuditLog(
  sessionId: string,
  consoleKey: string,
  fetchFn: typeof fetch = fetch,
  owners: readonly (string | null | undefined)[] = [],
): Promise<AuditDownloadResult> {
  const res = await fetchFn(auditLogUrl(sessionId), {
    headers: consoleKey ? { "X-Console-Api-Key": consoleKey } : {},
  });
  if (!res.ok) {
    const body = await res.json().catch(() => ({}));
    return { ok: false, error: `${res.status}: ${String((body as { detail?: string }).detail ?? "export failed")}` };
  }
  const text = scrubExport(await res.text(), owners);
  const seal = await verifyAuditSeal(text);
  const filename = auditFilenameFromHeader(res.headers.get("content-disposition"), sessionId);
  if (typeof document !== "undefined" && typeof URL !== "undefined" && typeof URL.createObjectURL === "function") {
    const blob = new Blob([text], { type: "application/json" });
    const href = URL.createObjectURL(blob);
    const a = document.createElement("a");
    a.href = href;
    a.download = filename;
    document.body.appendChild(a);
    a.click();
    a.remove();
    URL.revokeObjectURL(href);
  }
  return {
    ok: true,
    filename,
    bytes: text.length,
    seal,
    ...(seal.sha256 ? { sha256: seal.sha256, sealVerified: seal.status === "verified" } : {}),
  };
}

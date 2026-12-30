import { describe, expect, it } from "vitest";
import { auditFilenameFromHeader, auditLogUrl, downloadAuditLog } from "./auditExport";

describe("protocol inspector audit log export", () => {
  it("builds the session audit URL safely", () => {
    expect(auditLogUrl("SIM-abc123")).toBe("/api/sessions/SIM-abc123/audit");
    expect(auditLogUrl("live/test")).toBe("/api/sessions/live%2Ftest/audit");
  });

  it("reads the server Content-Disposition filename or falls back cleanly", () => {
    expect(auditFilenameFromHeader('attachment; filename="pawline-audit-PAW-4091.json"', "SIM-1")).toBe(
      "pawline-audit-PAW-4091.json",
    );
    expect(auditFilenameFromHeader(null, "SIM-demo")).toBe("pawline-audit-SIM-demo.json");
  });

  it("sends X-Console-Api-Key when set and reports filename and size", async () => {
    let seenUrl = "";
    let seenKey = "";
    const fakeFetch = (async (input: RequestInfo | URL, init?: RequestInit) => {
      seenUrl = String(input);
      seenKey = (init?.headers as Record<string, string>)?.["X-Console-Api-Key"] ?? "";
      return new Response(JSON.stringify({ schema: "pawline.audit/v1", redaction: "PIN digits masked" }), {
        status: 200,
        headers: { "Content-Disposition": 'attachment; filename="pawline-audit-PAW-4091.json"' },
      });
    }) as typeof fetch;

    const res = await downloadAuditLog("SIM-demo", "op-secret-key", fakeFetch);
    expect(seenUrl).toBe("/api/sessions/SIM-demo/audit");
    expect(seenKey).toBe("op-secret-key");
    expect(res.ok).toBe(true);
    expect(res.filename).toBe("pawline-audit-PAW-4091.json");
    expect(res.bytes).toBeGreaterThan(20);
  });

  it("returns the server error detail on 401/404 without throwing", async () => {
    const fakeFetch = (async () =>
      new Response(JSON.stringify({ detail: "console API key required" }), { status: 401 })) as typeof fetch;
    const res = await downloadAuditLog("live", "", fakeFetch);
    expect(res).toEqual({ ok: false, error: "401: console API key required" });
  });

  it("extracts the canonical SHA-256 integrity seal when present", async () => {
    const sha = "a".repeat(64);
    const fakeFetch = (async () =>
      new Response(
        JSON.stringify({
          schema: "pawline.audit/v1",
          integrity: { algorithm: "SHA-256", canonicalSha256: sha },
        }),
        { status: 200, headers: { "Content-Disposition": 'attachment; filename="pawline-audit-SEAL.json"' } },
      )) as typeof fetch;
    const res = await downloadAuditLog("SIM-seal", "", fakeFetch);
    expect(res.ok).toBe(true);
    expect(res.sha256).toBe(sha);
  });
});

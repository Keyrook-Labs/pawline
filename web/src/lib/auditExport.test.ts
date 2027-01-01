import { describe, expect, it, vi } from "vitest";
import { auditFilenameFromHeader, auditLogUrl, downloadAuditLog } from "./auditExport";
import { canonicalAuditJson, formatSealCheckMessage, formatSealSuffix, sha256Hex, verifyAuditSeal } from "./auditSeal";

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

  it.each(["missing", "rejected"])("never claims a match when WebCrypto is %s", async (failure) => {
    const raw = JSON.stringify({
      tier: "SAFE_MONITOR", integrity: { algorithm: "SHA-256", canonicalSha256: "a".repeat(64) },
    });
    const digest = vi.fn().mockRejectedValue(new Error("Digest unavailable"));
    vi.stubGlobal("crypto", failure === "missing" ? {} : { subtle: { digest } });
    try {
      const seal = await verifyAuditSeal(raw);
      expect(seal.status).toBe("unavailable");
      expect(formatSealCheckMessage("case.json", seal)).toContain("Could not verify");
      const download = await downloadAuditLog("SIM-seal", "", async () => new Response(raw));
      expect(download.ok).toBe(true);
      expect(download.sealVerified).toBeUndefined();
      expect(formatSealSuffix(download.seal!)).toContain("not verified");
    } finally {
      vi.unstubAllGlobals();
    }
  });

  it("verifies a genuine WebCrypto SHA-256 seal (preserving Python 0.0 floats) and flags 1-byte tamper", async () => {
    const rawPayload = '{"schema":"pawline.audit/v1","latencyMs":0.0,"tier":"CRITICAL_ER"}';
    const sha = await sha256Hex(canonicalAuditJson(rawPayload));
    // Independent reference from server.audit.seal_audit with latencyMs=0.0.
    expect(sha).toBe("dd0089d7e3ebd0af0e49960888cd3f434dc5fa61887f4bfd0886ce9f253ab12b");
    const sealed = `{"schema":"pawline.audit/v1","latencyMs":0.0,"tier":"CRITICAL_ER","integrity":{"algorithm":"SHA-256","canonicalSha256":"${sha}"}}`;
    const okRes = await downloadAuditLog(
      "SIM-seal",
      "",
      (async () => new Response(sealed, { status: 200, headers: { "Content-Disposition": 'attachment; filename="pawline-audit-SEAL.json"' } })) as typeof fetch,
    );
    expect(okRes.ok).toBe(true);
    expect(okRes.sha256).toBe(sha);
    expect(okRes.sealVerified).toBe(true);

    const tampered = sealed.replace("CRITICAL_ER", "SAFE_MONITOR");
    const badRes = await downloadAuditLog(
      "SIM-tamper",
      "",
      (async () => new Response(tampered, { status: 200 })) as typeof fetch,
    );
    expect(badRes.ok).toBe(true);
    expect(badRes.sealVerified).toBe(false);

    const verifiedSeal = await verifyAuditSeal(sealed);
    expect(verifiedSeal.status).toBe("verified");
    expect(formatSealCheckMessage("pawline-audit-SEAL.json", verifiedSeal)).toContain("✓ (0 bytes tampered)");

    const tamperedSeal = await verifyAuditSeal(tampered);
    expect(tamperedSeal.status).toBe("mismatch");
    expect(tamperedSeal.actual).toMatch(/^[0-9a-f]{64}$/);
    expect(formatSealCheckMessage("pawline-audit-SEAL.json", tamperedSeal)).toContain("TAMPER DETECTED");
    expect(formatSealCheckMessage("empty.json", await verifyAuditSeal("{}"))).toContain("No valid SHA-256");
  });
});

/**
 * The ER SBAR handoff as redacted Markdown (`pawline-sbar-<case>.md`), for an EHR note or a Slack thread.
 *
 * A pure formatter over the same `SbarBrief` the intake sheet shows, so the numbers match the sheet. Every value is
 * stripped of invisible characters, redacted (see redact.ts: phone numbers, Twilio SIDs, tokens, PIN digits, emails,
 * street addresses, the owner's name) and then escaped, in that order, so nothing a caller said or a record holds can
 * become a link, heading, image, HTML or @mention.
 */
import { OWNER_WITHHELD, REDACTED, normalise, redact } from "./redact";
import type { SbarBrief, SbarKey } from "./sbar";

export { OWNER_WITHHELD, REDACTED, normalise, redact };

export function escapeMarkdown(text: string): string {
  return (
    normalise(text)
      .replace(/\b(https?|ftp|mailto):/gi, "$1[:]") // no autolinks; the address stays readable
      .replace(/\bwww\./gi, "www[.]")
      .replace(/[\\`*_[\]<>|~&$]/g, "\\$&")
      .replace(/@(?=[\w!])/g, "@\u200b") // no @channel or @user pings
      // A value at the start of a list item could otherwise open a heading or a nested list.
      .replace(/^([#+=-])/, "\\$1")
      .replace(/^(\d{1,9})([.)])(?=\s|$)/, "$1\\$2")
  );
}

export function sbarFilename(caseId: string): string {
  const safe = normalise(caseId).replace(/[^A-Za-z0-9_-]+/g, "_").slice(0, 40);
  return `pawline-sbar-${safe || "case"}.md`;
}

/** UTC, so the same export reads the same on every machine it travels to. */
const stamp = (d: Date) => `${d.toISOString().slice(0, 10)} ${d.toISOString().slice(11, 16)} UTC`;
const epoch = (seconds: number) => stamp(new Date(seconds * 1000));

export function sbarMarkdown(b: SbarBrief, preparedAt: Date = new Date()): string {
  const safe = (value: string) => escapeMarkdown(redact(value, b.owner, b.publicAddresses));
  const item = (value: string) => `- ${safe(value)}`;
  const section = (key: SbarKey) => b.sections.find((s) => s.key === key)!;
  const block = (key: SbarKey) => [`## ${key} · ${section(key).label}`, "", ...section(key).lines.map(item), ""];
  const list = (title: string, values: string[]) => (values.length ? [`**${title}**`, "", ...values.map(item), ""] : []);
  // Timestamps are our own, so only the case text goes through redaction.
  const timeline = b.trail.map((r) => {
    const bay = r.bay ? `bay ${r.bay}` : null;
    const what = safe([`Rev ${r.revision}`, r.exposure, r.triage, bay, r.change].filter(Boolean).join(" · "));
    return r.at > 1e9 ? `- ${epoch(r.at)} · ${what}` : `- ${what}`;
  });
  if (b.exposureAt !== null) timeline.unshift(`- Estimated exposure: ${epoch(b.exposureAt)} (from the caller's report)`);

  return [
    `# Vet ER SBAR handoff · ${safe(b.caseLine)}`,
    "",
    `- **Acuity:** ${b.acuity.code} · ${safe(b.acuity.label)} · ${safe(b.acuity.priority)}`,
    `- **Reason:** ${safe(b.acuity.reason)}`,
    `- **Destination:** ${safe(b.arrival.destination)}`,
    `- **ETA:** ${safe([b.arrival.eta, b.arrival.detail].filter(Boolean).join(" · "))}`,
    "",
    `Prepared ${stamp(preparedAt)} by Pawline. Redacted: phone numbers, Twilio SIDs, tokens, PINs, emails, caller addresses and the owner's name are removed.`,
    "",
    "## Safety flags",
    "",
    ...b.flags.map((f, i) => (i === 0 ? `- **${safe(f)}**` : item(f))),
    "",
    "## Patient",
    "",
    `- **Name:** ${safe(b.patient.name)}`,
    `- **Signalment:** ${safe(b.patient.signalment)}`,
    `- **Weight:** ${safe(b.patient.weight)}`,
    "",
    ...block("S"),
    ...block("B"),
    ...block("A"),
    "### Severity thresholds and source",
    "",
    ...(section("A").notes ?? []).map(item),
    "",
    ...block("R"),
    "## Timeline",
    "",
    ...timeline,
    "",
    "## Owner safety checklist",
    "",
    ...list("Do", b.checklist.do),
    ...list("Don't", b.checklist.dont),
    "---",
    "",
    safe(b.footer),
    ...(b.voiceLatency ? ["", safe(b.voiceLatency)] : []),
    "",
  ].join("\n");
}

/** Saves the Markdown from the browser and returns the file name. */
export function downloadSbar(brief: SbarBrief, preparedAt: Date = new Date()): string {
  const filename = sbarFilename(brief.caseId);
  const blob = new Blob([sbarMarkdown(brief, preparedAt)], { type: "text/markdown;charset=utf-8" });
  const href = URL.createObjectURL(blob);
  const a = document.createElement("a");
  a.href = href;
  a.download = filename;
  document.body.appendChild(a);
  a.click();
  a.remove();
  URL.revokeObjectURL(href);
  return filename;
}

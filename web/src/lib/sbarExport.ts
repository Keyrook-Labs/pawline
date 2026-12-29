/**
 * The ER SBAR handoff as redacted Markdown (`pawline-sbar-<case>.md`), for an EHR note or a Slack thread.
 *
 * A pure formatter over the same `SbarBrief` the intake sheet shows, so the numbers match the sheet. Every value is
 * normalised, redacted (phone numbers, tokens, PIN digits, the owner's name) and then escaped, in that order, so
 * nothing a caller said or a record holds can become a link, heading, image, HTML or @mention.
 */
import type { SbarBrief, SbarKey } from "./sbar";

export const REDACTED = "[redacted]";
export const OWNER_WITHHELD = "Owner on file (name withheld)";

// Soft hyphens, zero-width and bidirectional-override characters can split a phone number or a token so that it
// slips past redaction, or reorder what the reader sees.
const INVISIBLE = /[\u00ad\u034f\u061c\u180e\u200b-\u200f\u202a-\u202e\u2060-\u2064\u2066-\u206f\ufeff]/g;
// Newlines and other controls: each value stays on its own line, so it cannot open a new Markdown block.
const BREAKS = /[\u0000-\u0020\u007f-\u00a0\u2028\u2029\s]+/g;

// Phone separators, including the Unicode dashes that word processors and speech-to-text substitute for "-".
const DASH = String.raw`\-\u2010-\u2015\u2212`;
const SEP = String.raw`[\s.${DASH}]`;

const SECRETS = [
  /\b(?:AC|AP|CA|CF|MM|MZ|PN|RE|SK|SM|VX)[0-9a-f]{32}\b/gi, // Twilio SIDs
  /\bSIM-[\w-]{16,}/gi, // simulator session IDs open that session's feed
  /\bsk-[\w-]{16,}/g, // model provider keys
  /\beyJ[\w-]{4,}\.[\w-]{4,}\.[\w-]+/g, // JWTs
  /\bBearer\s+[\w.~+/=-]{8,}/gi,
  /\b[0-9a-f]{32,}\b/gi, // any other long hex secret
  new RegExp(String.raw`\+\s?\d(?:[\s().${DASH}]{0,3}\d){6,14}`, "g"), // international numbers
  new RegExp(String.raw`(?<![\w.])(?:1${SEP}?)?(?:\(\d{3}\)|\d{3}${SEP})\s?\d{3}${SEP}?\d{4}(?!\w)`, "g"), // North American
  /(?<![\w.,-])\d{10,15}(?!\w|[.,]\d)/g, // bare digit runs
  new RegExp(String.raw`(?<![\w.${DASH}])\d{3}[.${DASH}]\d{4}(?!\w|[.${DASH}]\d)`, "g"), // local 7-digit numbers
];
const SPOKEN_PIN = /(\b(?:PIN|c[oó]digo)\b\D{0,12})\d(?:[\s-]?\d){3,}/gi;

export function normalise(text: string): string {
  return text.normalize("NFKC").replace(INVISIBLE, "").replace(BREAKS, " ").trim();
}

export function redact(text: string, owner: string | null = null): string {
  let out = SECRETS.reduce((t, pattern) => t.replace(pattern, REDACTED), normalise(text));
  out = out.replace(SPOKEN_PIN, `$1${REDACTED}`);
  const name = owner ? normalise(owner) : "";
  return name ? out.split(`Owner ${name}`).join(OWNER_WITHHELD).split(name).join(REDACTED) : out;
}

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
  const safe = (value: string) => escapeMarkdown(redact(value, b.owner));
  const item = (value: string) => `- ${safe(value)}`;
  const section = (key: SbarKey) => b.sections.find((s) => s.key === key)!;
  const block = (key: SbarKey) => [`## ${key} · ${section(key).label}`, "", ...section(key).lines.map(item), ""];
  const list = (title: string, values: string[]) => (values.length ? [`**${title}**`, "", ...values.map(item), ""] : []);
  // Timestamps are our own, so only the case text goes through redaction.
  const timeline = b.trail.map((r) => {
    const what = safe([`Rev ${r.revision}`, r.exposure, r.triage, `bay ${r.bay}`, r.change].join(" · "));
    return r.at > 1e9 ? `- ${epoch(r.at)} · ${what}` : `- ${what}`;
  });
  if (b.exposureAt !== null) timeline.unshift(`- Estimated exposure: ${epoch(b.exposureAt)} (from the caller's report)`);

  return [
    `# Vet ER SBAR handoff · ${safe(b.caseLine)}`,
    "",
    `- **Acuity:** ${b.acuity.code} · ${safe(b.acuity.label)} · ${safe(b.acuity.priority)}`,
    `- **Reason:** ${safe(b.acuity.reason)}`,
    `- **ER bay:** ${safe(b.arrival.destination)}`,
    `- **ETA:** ${safe([b.arrival.eta, b.arrival.detail].filter(Boolean).join(" · "))}`,
    "",
    `Prepared ${stamp(preparedAt)} by Pawline. Redacted: phone numbers, tokens, PINs and the owner's name are removed.`,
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

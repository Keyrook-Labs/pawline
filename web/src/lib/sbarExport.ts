/**
 * The ER SBAR handoff as redacted Markdown (`pawline-sbar-<case>.md`), for an EHR note or a Slack thread.
 *
 * A pure formatter over the same `SbarBrief` the intake sheet shows, so the numbers match the sheet. Every value is
 * stripped of invisible characters, redacted (phone numbers, tokens, PIN digits, the owner's name) and then escaped,
 * in that order, so nothing a caller said or a record holds can become a link, heading, image, HTML or @mention.
 */
import type { SbarBrief, SbarKey } from "./sbar";

export const REDACTED = "[redacted]";
export const OWNER_WITHHELD = "Owner on file (name withheld)";

// Characters nobody sees (soft hyphens, zero-width and bidi-override marks, every Unicode format or default-ignorable
// code point, non-whitespace controls) can split a phone number or a token past redaction, or reorder the text.
const HIDDEN = /[\p{Cf}\p{Default_Ignorable_Code_Point}\u0000-\u0008\u000e-\u001f\u007f-\u0084\u0086-\u009f]/gu;
// Newlines and other whitespace: each value stays on its own line, so it cannot open a new Markdown block.
const BREAKS = /[\s\u0085]+/g;

// Phone separators, including the Unicode dashes that word processors and speech-to-text substitute for "-".
const DASH = String.raw`\-\u2010-\u2015\u2212`;
const SEP = String.raw`[\s.${DASH}]`;

/**
 * A secret as guard, body and guard. The guards stop a match inside a longer word or number. Text that carried hidden
 * characters is matched by the body alone, because removing them can glue a secret to its neighbour ("call" + U+200B +
 * the number); the rest of a digit run goes with it.
 */
const secret = (before: string, body: string, after: string, flags = "g") => ({
  guarded: new RegExp(before + body + after, flags),
  glued: new RegExp(String.raw`(?:${body})\d*`, flags),
});
const WORD = String.raw`\b`;

const SECRETS = [
  secret(WORD, "(?:AC|AP|CA|CF|MM|MZ|PN|RE|SK|SM|VX)[0-9a-f]{32}", WORD, "gi"), // Twilio SIDs
  secret(WORD, String.raw`SIM-[\w-]{16,}`, "", "gi"), // simulator session IDs open that session's feed
  secret(WORD, String.raw`sk-[\w-]{16,}`, ""), // model provider keys
  secret(WORD, String.raw`eyJ[\w-]{4,}\.[\w-]{4,}\.[\w-]+`, ""), // JWTs
  secret(WORD, String.raw`Bearer\s+[\w.~+/=-]{8,}`, "", "gi"),
  secret(WORD, "[0-9a-f]{32,}", WORD, "gi"), // any other long hex secret
  secret("", String.raw`\+\s?\d(?:[\s().${DASH}]{0,3}\d){6,14}`, ""), // international numbers
  secret( // North American
    String.raw`(?<![\w.])`,
    String.raw`(?:1${SEP}?)?(?:\(\d{3}\)|\d{3}${SEP})\s?\d{3}${SEP}?\d{4}`,
    String.raw`(?!\w)`,
  ),
  secret(String.raw`(?<![\w.,-])`, String.raw`\d{10,15}`, String.raw`(?!\w|[.,]\d)`), // bare digit runs
  secret(String.raw`(?<![\w.${DASH}])`, String.raw`\d{3}[.${DASH}]\d{4}`, String.raw`(?!\w|[.${DASH}]\d)`), // local 7-digit
];
const spokenPin = (keyword: string) => new RegExp(String.raw`(${keyword}\D{0,12})\d(?:[\s-]?\d){3,}`, "gi");
const SPOKEN_PIN = {
  guarded: spokenPin(String.raw`\b(?:PIN|c[oó]digo)\b`),
  glued: spokenPin("(?:PIN|c[oó]digo)(?![a-z])"), // "Pinscher 1026 mg" is still not a PIN
};

function mask(text: string, edges: "guarded" | "glued"): string {
  const out = SECRETS.reduce((t, s) => t.replace(s[edges], REDACTED), text);
  return out.replace(SPOKEN_PIN[edges], `$1${REDACTED}`);
}

export function normalise(text: string): string {
  return text.replace(HIDDEN, "").normalize("NFC").replace(BREAKS, " ").trim();
}

export function redact(text: string, owner: string | null = null): string {
  const edges = text.search(HIDDEN) < 0 ? "guarded" : "glued";
  let out = mask(normalise(text), edges);
  // Fullwidth and other compatibility forms hide digits and letters from the patterns. Fold them and look again, but
  // keep the original characters (º, ½) unless that turns something up.
  const folded = out.normalize("NFKC");
  if (folded !== out) {
    const masked = mask(folded, edges);
    if (masked !== folded) out = masked;
  }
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

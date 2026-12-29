/**
 * Browser-side redaction for everything that leaves the console: the SBAR Markdown, the copied brief and the audit
 * download. Invisible characters are removed before matching, so they cannot split a secret past the patterns.
 * The server redacts the audit JSON itself (server/audit.py); this is a second pass.
 */

export const REDACTED = "[redacted]";
export const OWNER_WITHHELD = "Owner on file (name withheld)";

/** Clinic addresses are where the pet is going, not personal data. These are the demo directory's. */
export const DEMO_CLINIC_ADDRESSES = ["1420 Fairview Ave N", "88 Pier Street", "5100 Meridian Ave"];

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
const TWILIO_SID = "(?:AC|AP|CA|CF|MM|MZ|PN|RE|SK|SM|VX)[0-9a-f]{32}"; // account, call, key, message... SIDs

const SECRETS = [
  secret("", String.raw`[\w.+-]+@[\w-]+(?:\.[\w-]+)+`, ""), // email, before the digit patterns bite into it
  secret(WORD, TWILIO_SID, WORD, "gi"),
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

// Street addresses: a full street word in any case ("12 oak street"), or an abbreviation after capitalised names
// ("1420 Fairview Ave N"). "7 minute drive" and "2 on the way" are not addresses.
const UNITS = "(?:minutes?|mins?|hours?|hrs?|miles?|mi|mg|kg|lbs?|pounds?|grams?|oz|bars?|tablets?|pills?|squares?|pieces?)";
const APT = String.raw`(?:,?\s*(?:[Aa]pt|[Aa]partment|[Uu]nit|[Ss]uite|[Ss]te)\.?\s*[\w-]+|,?\s*#\s*[\w-]+)?`;
const ADDRESSES = [
  new RegExp(
    String.raw`\b\d{1,6}[a-z]?\s+(?:(?!(?:${UNITS}|ago|of|the|on|in|at)\b)[\p{L}\p{N}_.'-]+\s+){1,4}?` +
      String.raw`(?:street|avenue|boulevard|road|lane|court|terrace|parkway|highway)\b\.?${APT}`,
    "giu",
  ),
  new RegExp(
    String.raw`\b\d{1,6}\s+(?:[NSEW]\.?\s+)?(?:[\p{Lu}\p{N}][\p{L}\p{N}_.'-]*\s+){1,4}?` +
      String.raw`(?:St|Ave|Av|Rd|Blvd|Dr|Drive|Ln|Ct|Way|Pl|Place|Cir|Circle|Pkwy|Hwy)\b\.?(?:\s+(?:N|S|E|W|NE|NW|SE|SW)\b)?${APT}`,
    "gu",
  ),
  /\b[A-Z]{2}\s+\d{5}(?:-\d{4})?\b/g, // "WA 98103"
];

function maskAddresses(text: string, keep: readonly string[]): string {
  const kept: string[] = [];
  let out = text;
  for (const address of [...keep].sort((a, b) => b.length - a.length)) {
    if (address && out.includes(address)) {
      out = out.split(address).join(String.fromCharCode(0xe000 + kept.length));
      kept.push(address);
    }
  }
  for (const pattern of ADDRESSES) out = out.replace(pattern, REDACTED);
  return kept.reduce((t, address, i) => t.split(String.fromCharCode(0xe000 + i)).join(address), out);
}

function mask(text: string, edges: "guarded" | "glued", keep: readonly string[]): string {
  const out = SECRETS.reduce((t, s) => t.replace(s[edges], REDACTED), maskAddresses(text, keep));
  return out.replace(SPOKEN_PIN[edges], `$1${REDACTED}`);
}

export function normalise(text: string): string {
  return text.replace(HIDDEN, "").normalize("NFC").replace(BREAKS, " ").trim();
}

const escapeRegExp = (s: string) => s.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");

/** The full name (any case), then each part of it as written or capitalised: "Maya Chen", "Maya", "Chen". */
export function namePatterns(name: string): RegExp[] {
  const full = normalise(name);
  if (full.length < 2) return [];
  const whole = (body: string, flags: string) => new RegExp(String.raw`(?<![\p{L}\p{N}_])${body}(?![\p{L}\p{N}_])`, flags);
  const parts = full.split(/[\s,]+/).filter((p) => p.length >= 2);
  return [
    whole(full.split(" ").map(escapeRegExp).join(String.raw`\s+`), "giu"),
    ...parts.map((p) => whole(`(?:${escapeRegExp(p)}|${escapeRegExp(p.toUpperCase())})`, "gu")),
  ];
}

function maskNames(text: string, owner: string): string {
  const name = normalise(owner);
  if (!name) return text;
  const out = text.split(`Owner ${name}`).join(OWNER_WITHHELD);
  return namePatterns(name).reduce((t, pattern) => t.replace(pattern, REDACTED), out);
}

export function redact(text: string, owner: string | null = null, keep: readonly string[] = DEMO_CLINIC_ADDRESSES): string {
  const edges = text.search(HIDDEN) < 0 ? "guarded" : "glued";
  let out = mask(normalise(text), edges, keep);
  // Fullwidth and other compatibility forms hide digits and letters from the patterns. Fold them and look again, but
  // keep the original characters (º, ½) unless that turns something up.
  const folded = out.normalize("NFKC");
  if (folded !== out) {
    const masked = mask(folded, edges, keep);
    if (masked !== folded) out = masked;
  }
  return owner ? maskNames(out, owner) : out;
}

/** Last check on a downloaded audit file: no Twilio SID and no known owner name, whatever the server sent. */
export function scrubExport(raw: string, owners: readonly (string | null | undefined)[] = []): string {
  const out = raw.replace(new RegExp(String.raw`\b${TWILIO_SID}\b`, "gi"), REDACTED);
  return owners.reduce<string>((t, owner) => (owner ? namePatterns(owner).reduce((u, p) => u.replace(p, REDACTED), t) : t), out);
}

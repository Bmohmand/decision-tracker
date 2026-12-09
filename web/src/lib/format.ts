import type { FlagRecord } from "./api";

const KINDS: Record<string, string> = {
  version_pin: "version pin",
  tuning_constant: "tuning constant",
  skipped_test: "skipped test",
  lint_suppression: "lint suppression",
  marker_comment: "hack / note",
};

export const kindLabel = (kind: string) => KINDS[kind] ?? kind.replaceAll("_", " ");

export const plural = (n: number, one: string, many = one + "s") =>
  `${n} ${n === 1 ? one : many}`;

/** A commit message's subject line; the body is shown only on the decision page. */
export const firstLine = (text: string) => text.split("\n")[0].trim();

export const shortSha = (sha: string) => (/^[0-9a-f]{12,}$/.test(sha) ? sha.slice(0, 7) : sha);

/** The API returns UTC. SQLite drops the offset, so add it back before parsing. */
export function when(iso: string): string {
  const d = new Date(/[zZ]|[+-]\d\d:?\d\d$/.test(iso) ? iso : iso + "Z");
  return d.toLocaleDateString("en-US", { month: "short", day: "numeric", timeZone: "UTC" });
}

/** A flag's `detail` is free-form JSON in the contract; read a text field from it safely. */
export function detailText(flag: FlagRecord, key: string): string | null {
  const v = flag.detail?.[key];
  return typeof v === "string" && v ? v : null;
}

/** Shorter evidence: "botocore declared ==1.31.0 in requirements.txt; assumption <1.31"
 * keeps the part before the semicolon. */
export const evidence = (text: string | null) => (text ? text.split(";")[0] : null);

export const decisionHref = (repo: string, id: string) => `/${repo}/decisions/${id}`;

/** Open flags by decision. A decision only gets status `stale` once the change is on main,
 * so while a PR is open the STALE badge has to come from its flags. */
export function openFlags(flags: FlagRecord[]) {
  const stale = new Map<string, FlagRecord>();
  const undo = new Map<string, FlagRecord>();
  for (const f of flags) {
    if (f.state !== "open") continue;
    const by = f.kind === "stale" ? stale : undo;
    if (!by.has(f.decision.id)) by.set(f.decision.id, f);
  }
  return { stale, undo };
}

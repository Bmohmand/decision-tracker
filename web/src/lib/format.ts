import type { FlagRecord } from "./api";

const KINDS: Record<string, string> = {
  version_pin: "version pin",
  tuning_constant: "tuning constant",
  skipped_test: "skipped test",
  lint_suppression: "lint suppression",
  marker_comment: "HACK or NOTE comment",
};

export const kindLabel = (kind: string) => KINDS[kind] ?? kind.replaceAll("_", " ");

/** First letter up, for a label that starts a line. */
export const sentence = (text: string) => text.charAt(0).toUpperCase() + text.slice(1);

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

/** Shorter evidence: "botocore declared ==1.31.0 in requirements.txt; assumption <1.31"
 * keeps the part before the semicolon. */
export const evidence = (text: string | null) => (text ? text.split(";")[0] : null);

export const decisionHref = (repo: string, id: string) => 
  `/${repo}/decisions/${encodeURIComponent(id)}`;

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

/** The line on GitHub as it is now. `line` is the current line number (sync moves it as the
 *  file changes), so the link is to the default branch, not the commit that wrote the line. */
export const githubLine = (repo: string, path: string, line: number) =>
  `https://github.com/${repo}/blob/HEAD/${path
    .split("/")
    .map(encodeURIComponent)
    .join("/")}#L${line}`;

/** How a comment is written in this file, for the "add a reason" hint. */
export const commentPrefix = (path: string) =>
  /\.(js|jsx|ts|tsx|go|java|kt|rs|c|cc|cpp|h|cs|swift|scala)$/.test(path) ? "//" : "#";

/** Things to act on: decisions stale on main plus every open flag. The nav and the inbox's
 *  "All open" tab use the same number. */
export function toActOn(flags: FlagRecord[], staleOnMain: number) {
  return flags.filter((f) => f.state === "open").length + staleOnMain;
}

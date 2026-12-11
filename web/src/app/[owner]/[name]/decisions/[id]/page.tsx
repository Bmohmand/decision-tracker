import { assertView } from "@/lib/access";
import Link from "next/link";
import { notFound } from "next/navigation";

import {
  addAssumption,
  approveDecision,
  resolveDecision,
  reviewAssumption,
  writeReason,
} from "@/app/actions";
import { Badge, buttonClass, Card, ErrorNote, SectionTitle, StaleBanner, Ticks } from "@/components/ui";
import { getDecision, getFlags, listDecisions } from "@/lib/api";
import type { Assumption, Decision, DecisionDetail, EventRecord, FlagRecord } from "@/lib/api";
import { writesEnabled } from "@/lib/auth";
import { decisionHref, evidence, kindLabel, shortSha, when } from "@/lib/format";

import { RejectButton } from "./reject-button";

function checkText(a: Assumption): string {
  const p = a.check_params ?? {};
  if (a.check_type === "dependency" && typeof p.package === "string") {
    return `dependency: ${p.package} ${typeof p.specifier === "string" ? p.specifier : ""}`;
  }
  if (a.check_type === "decision" && typeof p.decision_id === "string") {
    const anchor = p.anchor;
    const path =
      anchor && typeof anchor === "object" && "path" in anchor && typeof anchor.path === "string"
        ? ` (${anchor.path})`
        : "";
    return `decision ${p.decision_id} still in place${path}`;
  }
  return `${a.check_type}: ${JSON.stringify(p)}`;
}

const SEMGREP_CLAUSES = ["pattern", "pattern-not", "pattern-inside", "pattern-not-inside"];

/** A semgrep check as lines of text: language, globs, expect, then one pattern clause per line
 *  (spec 05). Rendered as text in a code block, so React escapes whatever a pattern holds.
 *  Null for params that are not the shape the API stores: those get the generic rendering. */
function semgrepLines(p: Record<string, unknown>): string[] | null {
  const strings = (v: unknown): v is string[] =>
    Array.isArray(v) && v.every((x) => typeof x === "string");
  const list = (v: unknown): unknown[] => (Array.isArray(v) ? v : []);
  if (typeof p.language !== "string" || typeof p.expect !== "string") return null;
  if (!strings(p.globs) || p.globs.length === 0) return null;
  const clauses: string[] = [];
  if (typeof p.pattern === "string") clauses.push(`pattern: ${p.pattern}`);
  for (const clause of list(p.patterns)) {
    const c: Record<string, unknown> =
      typeof clause === "object" && clause !== null ? { ...clause } : {};
    for (const key of SEMGREP_CLAUSES) {
      if (typeof c[key] === "string") clauses.push(`${key}: ${c[key]}`);
    }
  }
  for (const alt of list(p["pattern-either"])) {
    if (typeof alt === "string") clauses.push(`pattern-either: ${alt}`);
  }
  if (clauses.length === 0) return null;
  return [
    `language: ${p.language}`,
    `globs: ${p.globs.join(", ")}`,
    `expect: ${p.expect}`,
    ...clauses,
  ];
}

function AssumptionCard({ a, flag, back, canWrite }: {
  a: Assumption;
  flag: FlagRecord | undefined;
  back: string;
  canWrite: boolean;
}) {
  const semgrep = a.check_type === "semgrep" ? semgrepLines(a.check_params ?? {}) : null;
  const pending = a.status === "pending";
  const broken = !pending && (flag !== undefined || a.value === "false");
  // false on main is BROKEN; false only in an open PR says which PR
  // a person's own check that a push to main found false: it won't count until fixed (#128)
  const deadOnMain = pending && a.approved_by && a.value === "false";
  const [tone, label] = deadOnMain
    ? (["undo", "FALSE ON MAIN"] as const)
    : pending
    ? (["unk", "PENDING"] as const)
    : a.status === "rejected"
      ? (["unk", "REJECTED"] as const)
      : a.value === "false"
        ? (["stale", "BROKEN"] as const)
        : flag
          ? (["stale", `FALSE IN PR #${flag.pr_number}`] as const)
          : a.value === "true"
            ? (["ok", "HOLDS"] as const)
            : (["unk", "UNKNOWN"] as const);
  const who =
    a.provenance === "human"
      ? `added by ${a.approved_by ?? "a person"}`
      : a.provenance === "agent"
        ? `suggested by an agent${a.branch ? ` on ${a.branch}` : ""}`
        : "suggested from the reason";
  const after = flag ? evidence(flag.detail?.after ?? null) : null;
  return (
    <div
      data-testid="assumption"
      className={`mb-2.5 rounded-lg border bg-card px-3.5 py-3 ${
        broken ? "border-staleline" : "border-line"
      }`}
    >
      <div className="flex items-center gap-2.5 font-semibold">
        <Badge tone={tone}>{label}</Badge>
        {a.statement}
        <span className="ml-auto text-[14px] font-normal text-muted">{who}</span>
      </div>
      <div className="mt-2 text-[14px] text-muted">
        {a.check_type ? (
          <>
            check{" "}
            {semgrep ? (
              <>
                <code>semgrep</code>
                <pre
                  data-testid="semgrep-check"
                  className="my-1.5 overflow-x-auto rounded-md border border-line bg-soft px-3 py-2 text-ink"
                >
                  <code className="bg-transparent! p-0!">
                    {semgrep.join("\n")}
                  </code>
                </pre>
              </>
            ) : (
              <code>{checkText(a)}</code>
            )}
            {a.reads && a.reads.length > 0 && (
              <>
                , reads{" "}
                {a.reads.map((r, i) => (
                  <span key={r}>
                    {i > 0 && ", "}
                    <code>{r}</code>
                  </span>
                ))}
              </>
            )}
          </>
        ) : (
          <>No check, so this is a note and never raises a flag.</>
        )}
      </div>
      {(a.value || flag) && (
        <dl className="mt-2 grid grid-cols-[72px_1fr] gap-x-2.5 gap-y-0.5 text-[14px]">
          {a.value && (
            <>
              <dt className="text-muted">{a.commit ? shortSha(a.commit) : "main"}</dt>
              <dd>
                <Badge tone={a.value === "true" ? "ok" : a.value === "false" ? "stale" : "unk"}>
                  {a.value}
                </Badge>{" "}
                {evidence(a.detail ?? null)}
              </dd>
            </>
          )}
          {flag && (
            <>
              <dt className="text-muted">PR #{flag.pr_number}</dt>
              <dd>
                <Badge tone="stale">false</Badge> {after}
              </dd>
            </>
          )}
        </dl>
      )}
      {pending && (
        <div className="mt-2.5 flex items-center gap-2 text-[14px] text-muted">
          {a.approved_by ? (
            deadOnMain ? (
              <>
                {canWrite && (
                  <form action={reviewAssumption}>
                    <input type="hidden" name="id" value={a.id} />
                    <input type="hidden" name="decision" value={a.decision_id} />
                    <input type="hidden" name="back" value={back} />
                    <button name="approve" value="false" className={buttonClass("plain", true)}>
                      Withdraw
                    </button>
                  </form>
                )}
                Approved by {a.approved_by}, but the check is false on main, so it doesn&apos;t
                count.{" "}
                {canWrite
                  ? "Withdraw it and add one with a corrected check."
                  : "It needs a corrected check."}
              </>
            ) : (
              <>Approved by {a.approved_by}. It starts counting once it&apos;s true on main.</>
            )
          ) : (
            <>
              {canWrite && (
                <form action={reviewAssumption} className="flex gap-2">
                  <input type="hidden" name="id" value={a.id} />
                  <input type="hidden" name="decision" value={a.decision_id} />
                  <input type="hidden" name="back" value={back} />
                  <button name="approve" value="true" className={buttonClass("primary", true)}>
                    Approve
                  </button>
                  <button name="approve" value="false" className={buttonClass("plain", true)}>
                    Reject
                  </button>
                </form>
              )}
              It starts counting once someone approves it
              {!canWrite && (
                <>
                  {" "}
                  (<code>/approve-assumption {a.id}</code> on a PR)
                </>
              )}{" "}
              and it&apos;s true on main.
            </>
          )}
        </div>
      )}
    </div>
  );
}

/** One end of a decision-to-decision edge: the other decision as stored now (null if its row
 * is gone), and whether the edge itself still waits for approval. */
type EdgeRow = {
  key: number;
  id: string;
  other: Decision | null;
  snippet: string;
  path: string;
  pending: boolean;
};

/** The decision this `decision` assumption points at. Null for every other kind. */
function target(a: Assumption, others: Decision[]): EdgeRow | null {
  const p = a.check_params ?? {};
  if (a.check_type !== "decision" || typeof p.decision_id !== "string") return null;
  const other = others.find((o) => o.id === p.decision_id) ?? null;
  return {
    key: a.id,
    id: p.decision_id,
    other,
    snippet: other?.snippet ?? "",
    path: other?.path ?? "",
    pending: a.status === "pending",
  };
}

/** Decision-to-decision edges in one direction (spec 03). Nothing at all when there are none.
 * The badge is the other decision's status; a pending edge is marked, an approved one is not. */
function Edges({ title, testid, repo, rows }: {
  title: string;
  testid: string;
  repo: string;
  rows: EdgeRow[];
}) {
  if (rows.length === 0) return null;
  return (
    <>
      <SectionTitle>{title}</SectionTitle>
      <Card className="p-0!">
        <ul data-testid={testid}>
          {rows.map((r) => {
            const mark = r.pending && (
              <span className="flex-none text-[13px] text-muted">pending approval</span>
            );
            const status = r.other?.status;
            return (
              <li key={r.key} className="border-t border-line first:border-t-0">
                {r.other ? (
                  <Link
                    href={decisionHref(repo, r.id)}
                    className="flex items-center gap-2 px-4 py-1.5 text-ink hover:bg-soft"
                  >
                    <code className="max-w-[260px] flex-none truncate">{r.snippet}</code>
                    <span className="flex-1 truncate text-muted">{r.path}</span>
                    {mark}
                    <Badge
                      tone={status === "stale" ? "stale" : status === "approved" ? "ok" : "unk"}
                    >
                      {status === "stale" ? "STALE" : status}
                    </Badge>
                  </Link>
                ) : (
                  <div className="flex items-center gap-2 px-4 py-1.5 text-muted">
                    <span className="flex-1 truncate">
                      unknown decision <code>{r.id}</code>
                    </span>
                    {mark}
                  </div>
                )}
              </li>
            );
          })}
        </ul>
      </Card>
    </>
  );
}

/** One line of history per event type the store writes. */
function describe(
  e: EventRecord,
  id: string,
  name: (id: unknown) => string,
): { text: string; tone?: "bad" | "good" } | null {
  const p = e.payload as Record<string, unknown>;
  const at = typeof p.commit === "string" ? ` at commit ${shortSha(p.commit)}` : "";
  switch (e.type) {
    case "assumption.pinned":
      return p.provenance === "human"
        ? { text: `Assumption pinned: "${p.statement}"`, tone: "good" }
        : { text: `${p.provenance === "agent" ? "Agent" : "LLM"} proposed "${p.statement}"` };
    case "decision.approval":
      return p.approval === "approved"
        ? { text: "Approved", tone: "good" }
        : { text: p.approval === "rejected" ? "Marked not a decision" : `Marked ${p.approval}` };
    case "assumption.reviewed":
      return { text: p.approve ? "Proposed assumption approved" : "Proposed assumption rejected" };
    case "decision.resolved":
      return {
        text:
          p.action === "still_valid"
            ? "Reviewed: still valid"
            : p.action === "retire"
              ? "Retired"
              : p.superseded_by === id
                ? `Replaced ${name(p.id)}`
                : `Superseded by ${name(p.superseded_by)}`,
        tone: "good",
      };
    case "decision.reason_written":
      return { text: `Reason written: "${String(p.reason ?? "").split("\n")[0]}"`, tone: "good" };
    case "flag.dismissed":
      return { text: "UNDO flag dismissed" };
    case "flag.answered":
      return { text: `Reviewed: still valid despite PR #${p.pr_number}`, tone: "good" };
    case "pr.flags": {
      const mine = (Array.isArray(p.flags) ? p.flags : []).filter(
        (f): f is [string, string, unknown] => Array.isArray(f) && f[1] === id,
      );
      if (mine.length === 0) return null;
      const stale = mine.some((f) => f[0] === "stale");
      return {
        text: `Flagged ${stale ? "STALE" : "UNDO"} by PR #${p.pr_number}${
          typeof p.pr_title === "string" ? ` (${p.pr_title})` : ""
        }`,
        tone: stale ? "bad" : undefined,
      };
    }
    // what a push to main records (spec 02)
    case "decision.stale":
      return {
        text: `Went stale on main${at}${
          typeof p.after === "string" ? `: ${evidence(p.after)}` : ""
        }`,
        tone: "bad",
      };
    case "main.recorded":
      return { text: `First seen on main${typeof p.to === "string" ? ` at commit ${shortSha(p.to)}` : ""}` };
    case "decision.reactivated":
      return { text: `The line is back on main${at}, so this is pending again` };
    case "decision.moved": // written by the rename handling from #71
      return {
        text:
          p.superseded_by === id
            ? `Carried over from ${p.from} when the file was renamed`
            : `File renamed to ${p.to}; continues as ${name(p.superseded_by)}`,
      };
    case "assumption.promoted":
      return { text: `Approved assumption is true on main${at}, so it counts now`, tone: "good" };
    case "assumption.retired_by_answer":
      return { text: "Broken assumption set aside by the still-valid answer" };
    default:
      return { text: e.type };
  }
}

function History({ d, name }: { d: DecisionDetail; name: (id: unknown) => string }) {
  const dot = { bad: "bg-stale", good: "bg-ok", none: "bg-[#b6bdc9]" };
  // each push to a PR records its flags again: show a PR's line when what it flags here
  // changes (a new kind or assumption, or flagged again after a push that cleared it), and
  // again after an answer or a dismissal
  const lastByPr = new Map<unknown, string>();
  const items = d.events
    .filter((e) => {
      const p = e.payload as { pr_number?: unknown; flags?: unknown };
      // a dismissal records no PR number: forget every PR's last line
      if (e.type === "flag.dismissed") lastByPr.clear();
      if (e.type === "flag.answered") lastByPr.delete(p.pr_number);
      if (e.type !== "pr.flags") return true;
      const mine = (Array.isArray(p.flags) ? p.flags : [])
        .filter((f): f is unknown[] => Array.isArray(f) && f[1] === d.id)
        .map((f) => `${String(f[0])}:${String(f[2] ?? "")}`)
        .sort()
        .join(",");
      const seen = lastByPr.get(p.pr_number) === mine;
      lastByPr.set(p.pr_number, mine);
      return !seen;
    })
    .map((e) => ({ e, line: describe(e, d.id, name) }))
    .filter((x) => x.line !== null)
    .reverse();
  return (
    <ol className="pl-1.5" data-testid="history">
      {items.map(({ e, line }) => (
        <li key={e.id} className="relative border-l-2 border-line pb-3.5 pl-5">
          <span
            className={`absolute top-1 -left-1.5 size-2.5 rounded-full border-2 border-card ${dot[line!.tone ?? "none"]}`}
          />
          {line!.text}
          <span className="block text-[13.5px] text-muted">
            {when(e.received_at)}
            {e.actor_login && ` · ${e.actor_login}`}
          </span>
        </li>
      ))}
      <li className="relative border-l-2 border-transparent pl-5">
        <span className="absolute top-1 -left-1.5 size-2.5 rounded-full border-2 border-card bg-[#b6bdc9]" />
        Line written
        <span className="block text-[13.5px] text-muted">
          {d.commit && `commit ${shortSha(d.commit)}`}
          {d.commit && d.origin && " · "}
          {d.origin}
        </span>
      </li>
    </ol>
  );
}

const field = "w-full rounded-md border border-line bg-card px-3 py-2";

function ReasonForm({ id, back }: { id: string; back: string }) {
  return (
    <form action={writeReason} className="mt-3" data-testid="reason-form">
      <input type="hidden" name="id" value={id} />
      <input type="hidden" name="back" value={back} />
      <label className="mb-1 block text-[14px] font-medium" htmlFor="reason">
        Write down why
      </label>
      <textarea
        id="reason"
        name="reason"
        required
        minLength={3}
        maxLength={2000}
        rows={2}
        placeholder="For example: 0.116 changed the lifespan API we rely on"
        className={field}
      />
      <div className="mt-2 flex items-center gap-3">
        <button className={buttonClass("primary", true)}>Save reason</button>
        <span className="text-[14px] text-muted">Saved under your GitHub name.</span>
      </div>
    </form>
  );
}

function AssumeForm({ id, back }: { id: string; back: string }) {
  return (
    <details className="rounded-lg border border-dashed border-line px-4 py-3" data-testid="assume-form">
      <summary className="cursor-pointer font-medium text-accent">Add an assumption</summary>
      <form action={addAssumption} className="mt-3 grid gap-3">
        <input type="hidden" name="id" value={id} />
        <input type="hidden" name="back" value={back} />
        <label className="grid gap-1 text-[14px]">
          <span className="font-medium">What has to stay true</span>
          <input
            name="statement"
            required
            minLength={3}
            maxLength={300}
            placeholder="botocore is below 1.31"
            className={field}
          />
        </label>
        <label className="grid gap-1 text-[14px]">
          <span className="font-medium">
            Check <span className="font-normal text-muted">(optional)</span>
          </span>
          <input
            name="check"
            maxLength={2000}
            placeholder="dependency:botocore<1.31"
            className={`${field} font-mono text-[14px]`}
          />
          <span className="text-muted">
            Same format as <code>/assume</code>: <code>dependency:</code>, <code>pattern:</code>,{" "}
            <code>config_value:</code>, <code>symbol:</code>, <code>semgrep:</code> or{" "}
            <code>decision:</code>. With a check, it starts counting after the next push to main
            finds it true. Without one, it&apos;s a note and never raises a flag.
          </span>
        </label>
        <div>
          <button className={buttonClass("primary", true)}>Add assumption</button>
        </div>
      </form>
    </details>
  );
}

export default async function DecisionPage({
  params,
  searchParams,
}: {
  params: Promise<{ owner: string; name: string; id: string }>;
  searchParams: Promise<{ error?: string }>;
}) {
  const { owner, name, id } = await params;
  const { error } = await searchParams;
  const repo = `${owner}/${name}`;
  await assertView(repo);
  const back = `/${repo}/decisions/${id}`;
  const canWrite = writesEnabled();
  const [d, flags, others] = await Promise.all([
    getDecision(id),
    getFlags(repo),
    listDecisions(repo),
  ]);
  // the id must belong to the repo in the URL, or its flags would silently not match
  if (!d || !others.some((o) => o.id === id)) notFound();

  const mine = flags.filter((f) => f.decision.id === id && f.state === "open");
  const staleFlags = mine.filter((f) => f.kind === "stale");
  // stale on main is the decision's status; an open PR only raises a STALE flag (spec 01)
  const onMain = d.status === "stale";
  const first = staleFlags[0];
  const kind = kindLabel(d.kind);
  // history lines name other decisions by what they are, not by id
  const nameOf = (other: unknown) => others.find((o) => o.id === other)?.snippet ?? String(other);
  // why it is stale on main: the push sync's last decision.stale event (spec 02)
  const cause = onMain
    ? (d.events.findLast((e) => e.type === "decision.stale")?.payload as
        | { assumption_id?: number; commit?: string; after?: string }
        | undefined)
    : undefined;
  const brokeOnMain = d.assumptions.find((a) => a.id === cause?.assumption_id);
  const reliesOn = d.assumptions
    .filter((a) => a.status === "approved" || a.status === "pending")
    .map((a) => target(a, others))
    .filter((r) => r !== null);
  const reliedOnBy = d.dependents.map((x) => ({
    key: x.assumption_id,
    id: x.decision_id,
    other: others.find((o) => o.id === x.decision_id) ?? null,
    snippet: x.snippet,
    path: x.path,
    pending: x.status === "pending",
  }));
  // only live decisions can replace this one
  const replacements = others.filter(
    (o) => o.id !== id && (o.status === "approved" || o.status === "pending"),
  );

  return (
    <>
      <p className="mb-3 text-[14px] text-muted">
        <Link href={`/${repo}`}>{repo}</Link> / <span className="font-mono">{d.path}</span> / line{" "}
        {d.line}
      </p>
      <h1 className="mb-1.5 flex flex-wrap items-center gap-2.5 text-[26px] leading-tight font-semibold">
        <span className="first-letter:uppercase">{kind}</span>
        <code className="text-[19px]!">{d.snippet}</code>
        {onMain ? (
          <Badge tone="stale">STALE</Badge>
        ) : (
          <Badge tone={d.status === "approved" ? "ok" : "unk"}>{d.status}</Badge>
        )}
        {!onMain &&
          staleFlags.map((f) => (
            <Badge key={f.id} tone="stale">
              STALE in PR #{f.pr_number}
            </Badge>
          ))}
      </h1>
      <p className="mb-5 text-muted">
        {d.level === "repo"
          ? "Applies to the whole repo."
          : d.symbol
            ? `Applies inside ${d.symbol}().`
            : `Applies to ${d.level === "file" ? "this file" : `this ${d.level}`}.`}
      </p>
      <ErrorNote message={error} />

      {d.status === "pending" && (
        <form
          action={approveDecision}
          data-testid="approve-decision"
          className="mb-4 flex items-center gap-2 rounded-lg border border-line bg-card px-3.5 py-2.5 text-muted"
        >
          <input type="hidden" name="id" value={id} />
          <input type="hidden" name="back" value={back} />
          <span className="flex-1">
            The scan found this and nobody has confirmed it yet. It&apos;s checked either way.
            {!canWrite && (
              <>
                {" "}
                To confirm it, comment <code>/approve {id}</code> on a PR.
              </>
            )}
          </span>
          {canWrite && (
            <>
              <button name="approve" value="true" className={buttonClass("primary", true)}>
                Approve decision
              </button>
              <RejectButton />
            </>
          )}
        </form>
      )}

      {(onMain || first) && (
        <StaleBanner
          title={
            onMain
              ? `This ${kind} may no longer be needed`
              : `If PR #${first.pr_number} merges, this ${kind} may no longer be needed`
          }
          actions={
            !canWrite ? (
              <span className="max-w-72 flex-none text-[14px] text-muted">
                {onMain ? (
                  <>
                    Answer on its <code>decision:stale</code> issue:{" "}
                    <code>/still-valid {id}</code>, <code>/retire {id}</code> or{" "}
                    <code>/supersede {id} &lt;other id&gt;</code>
                  </>
                ) : (
                  <>
                    Answer on PR #{first.pr_number}: <code>/still-valid {id}</code>
                  </>
                )}
              </span>
            ) : (
              <form action={resolveDecision} className="flex flex-none items-center gap-2">
                <input type="hidden" name="id" value={id} />
                <input type="hidden" name="back" value={back} />
                {!onMain && first.pr_number != null && (
                  <input type="hidden" name="pr" value={first.pr_number} />
                )}
                <button name="action" value="still_valid" className={buttonClass()}>
                  Still valid
                </button>
                {/* Supersede and retire change the decision on main right away, so they wait
                    until the change that breaks it has merged. While only an open PR raises the
                    STALE flag, "still valid" answers it and main stays as it is (spec 01). */}
                {onMain && replacements.length > 0 && (
                  <details className="relative">
                    <summary className={`${buttonClass()} list-none`}>Supersede</summary>
                    <div className="absolute right-0 z-10 mt-1 flex w-80 gap-2 rounded-lg border border-line bg-card p-2 shadow">
                      <select
                        name="superseded_by"
                        aria-label="Replaced by"
                        className="min-w-0 flex-1 rounded-md border border-line px-1"
                      >
                        {replacements.map((o) => (
                          <option key={o.id} value={o.id}>
                            {o.path}:{o.line} · {o.snippet}
                          </option>
                        ))}
                      </select>
                      <button name="action" value="supersede" className={buttonClass("primary")}>
                        Confirm
                      </button>
                    </div>
                  </details>
                )}
                {onMain && (
                  <button name="action" value="retire" className={buttonClass()}>
                    Retire
                  </button>
                )}
              </form>
            )
          }
        >
          {onMain ? (
            <span data-testid="stale-cause">
              {brokeOnMain ? (
                <>It relied on &quot;{brokeOnMain.statement}&quot;. That stopped being true on main</>
              ) : (
                <>Something it relied on is no longer true on main</>
              )}
              {cause?.commit && <> at commit {shortSha(cause.commit)}</>}
              {cause?.after && <>: {evidence(cause.after)}</>}. Decide whether it stays, then
              record it {canWrite ? "here" : "on its decision:stale issue"}.
            </span>
          ) : (
            <>
              {first.assumption ? (
                <>It relies on &quot;{first.assumption.statement}&quot;. </>
              ) : (
                <>Something it relies on changes. </>
              )}
              <Link href={`/${repo}/inbox`}>PR #{first.pr_number}</Link> makes that false. The
              PR doesn&apos;t touch this line, so nobody would have noticed. If it&apos;s still
              needed, mark it still valid. If not, remove it in that PR, and retire it{" "}
              {canWrite ? "here" : "with /retire"} once the PR merges.
            </>
          )}
        </StaleBanner>
      )}

      <div className="grid grid-cols-[1.6fr_1fr] items-start gap-4">
        <div>
          <SectionTitle>Why it&apos;s here</SectionTitle>
          <Card>
            {d.reason ? (
              <blockquote className="border-l-[3px] border-line bg-soft px-3.5 py-2.5 text-[15px] whitespace-pre-line">
                {d.reason}
              </blockquote>
            ) : (
              <p className="text-undo">
                No reason recorded.{d.origin && ` ${d.origin} wrote this line and probably knows.`}
              </p>
            )}
            {!d.reason && canWrite && <ReasonForm id={id} back={back} />}
            <div className="mt-2.5 text-[14px] text-muted">
              {[
                d.reason_source && `From ${d.reason_source}`,
                d.origin && `written by ${d.origin}`,
                d.approved_by && `approved by ${d.approved_by}`,
              ]
                .filter(Boolean)
                .join(", ")}
            </div>
          </Card>

          <SectionTitle>What it depends on</SectionTitle>
          {d.assumptions.length === 0 && (
            <p className="mb-2.5 text-muted">
              Nothing to check yet. What would have to change for this line to stop being
              needed?
            </p>
          )}
          {d.assumptions.map((a) => (
            <AssumptionCard
              key={a.id}
              a={a}
              back={back}
              flag={staleFlags.find((f) => f.assumption?.id === a.id)}
              canWrite={canWrite}
            />
          ))}
          {canWrite && <AssumeForm id={id} back={back} />}

          <Edges title="Relies on" testid="relies-on" repo={repo} rows={reliesOn} />
          <Edges title="Relied on by" testid="relied-on-by" repo={repo} rows={reliedOnBy} />
        </div>

        <div>
          <SectionTitle>Details</SectionTitle>
          <Card>
            <dl className="grid grid-cols-[96px_1fr] gap-x-3 gap-y-1.5">
              <dt className="text-muted">File</dt>
              <dd>
                {d.path}:{d.line}
              </dd>
              <dt className="text-muted">Line</dt>
              <dd className="min-w-0 break-words">
                <code>{d.snippet}</code>
              </dd>
              {d.check && (
                <>
                  <dt className="text-muted">Watches for</dt>
                  <dd>{d.check.description}</dd>
                </>
              )}
              {mine.length > 0 && (
                <>
                  <dt className="text-muted">Open flags</dt>
                  <dd data-testid="open-flags">
                    {mine.map((f) => (
                      <div key={f.id}>
                        <Link href={`/${repo}/inbox`}>PR #{f.pr_number}</Link>{" "}
                        <Badge tone={f.kind === "stale" ? "stale" : "undo"}>
                          {f.kind.toUpperCase()}
                        </Badge>{" "}
                        {f.kind === "stale" ? (
                          <>breaks &quot;{f.assumption?.statement}&quot;</>
                        ) : (
                          <Ticks text={f.detail?.detail ?? "changes this line"} />
                        )}
                      </div>
                    ))}
                  </dd>
                </>
              )}
              <dt className="text-muted">Id</dt>
              <dd>
                <code>{d.id}</code>
              </dd>
            </dl>
          </Card>

          <SectionTitle>History</SectionTitle>
          <Card>
            <History d={d} name={nameOf} />
          </Card>
        </div>
      </div>
    </>
  );
}

import { assertView } from "@/lib/access";
import Link from "next/link";
import type { ReactNode } from "react";

import { Badge, buttonClass, Card, ErrorNote, SectionTitle, StaleBanner } from "@/components/ui";
import { getFlags, getStats, getTree, listDecisions } from "@/lib/api";
import type { DecisionSummary, FlagRecord } from "@/lib/api";
import { decisionHref, firstLine, kindLabel, openFlags, plural, sentence, toActOn } from "@/lib/format";
import { placeModules } from "@/lib/tree";
import type { PlacedNode, Row } from "@/lib/tree";

type Open = ReturnType<typeof openFlags>;

const SHOW = [
  ["all", "Everything"],
  ["attention", "Needs an answer"],
  ["noreason", "No reason"],
  ["pending", "Pending approval"],
] as const;
type Show = (typeof SHOW)[number][0];

// Stale on main is the decision's status. An open PR only raises a STALE flag, and the
// decision keeps its status on main until that PR merges (spec 01).
function StatusBadge({ d, open }: { d: DecisionSummary; open: Open }) {
  if (d.status === "stale") return <Badge tone="stale">STALE</Badge>;
  // most decisions in a new repo are pending, so a badge on every row says nothing; the
  // "Pending approval" filter finds them, and the decision page says what pending means
  const status =
    d.status === "pending" ? null : (
      <Badge tone={d.status === "approved" ? "ok" : "unk"}>{d.status}</Badge>
    );
  const stale = open.stale.get(d.id);
  const undo = open.undo.get(d.id);
  return (
    <>
      {stale && <Badge tone="stale">STALE in PR #{stale.pr_number}</Badge>}
      {!stale && undo && <Badge tone="undo">PR #{undo.pr_number} changes it</Badge>}
      {status}
    </>
  );
}

function DecisionRow({ d, repo, open, depth, node }: {
  d: Row;
  repo: string;
  open: Open;
  depth: number;
  node: string;
}) {
  const flagged = open.stale.has(d.id);
  const stale = d.status === "stale" || flagged;
  return (
    <Link
      href={decisionHref(repo, d.id)}
      data-testid="decision-row"
      data-node={node}
      className={`block border-t border-line py-3 pr-5 text-ink ${
        stale ? "bg-stalebg" : "hover:bg-soft"
      }`}
      style={{ paddingLeft: 40 + depth * 22 }}
    >
      <div className="flex items-center gap-3">
        <span className="flex-none text-[14px] whitespace-nowrap text-muted">
          {sentence(kindLabel(d.kind))}
          {d.symbol ? ` in ${d.symbol}()` : ""}
        </span>
        <code className="min-w-0 truncate border-0! bg-transparent! p-0! text-[13px] text-ink" title={d.snippet}>{d.snippet}</code>
        {/* a module-level decision sits on its folder (spec 03); say which file holds it */}
        {d.file && (
          <span className="flex-none text-[14px] whitespace-nowrap text-muted">
            whole folder, in {d.file}
          </span>
        )}
        <span className="ml-auto flex flex-none gap-1.5">
          <StatusBadge d={d} open={open} />
        </span>
      </div>
      <div className="mt-1 text-[14.5px]">
        {d.reason ? (
          <>
            {/* struck through once the reason no longer holds on main, underlined in red while
                an open PR only questions it */}
            <span
              className={
                d.status === "stale"
                  ? "line-through decoration-stale decoration-[1.5px]"
                  : flagged
                    ? "underline decoration-stale decoration-wavy decoration-1 underline-offset-[3px]"
                    : "text-muted"
              }
            >
              {firstLine(d.reason)}
            </span>
            {d.origin && <span className="text-muted"> ({d.origin})</span>}
          </>
        ) : (
          <span className="text-undo">No reason recorded</span>
        )}
      </div>
    </Link>
  );
}

function flagCount(node: PlacedNode, open: Open): number {
  const here = node.decisions.filter((d) => open.stale.has(d.id)).length;
  return node.children.reduce((n, c) => n + flagCount(c, open), here);
}

function Node({ node, repo, open, depth }: {
  node: PlacedNode;
  repo: string;
  open: Open;
  depth: number;
}) {
  const flagged = flagCount(node, open);
  return (
    <>
      <div
        data-testid="tree-node"
        data-path={node.path}
        className={`flex items-center gap-2 border-t border-line py-2.5 pr-5 first:border-t-0 ${
          depth === 0 ? "bg-soft font-semibold" : "font-medium"
        }`}
        style={{ paddingLeft: 18 + depth * 22 }}
      >
        <span className="font-mono text-[14px]">
          {node.name}
          {node.dir ? "/" : ""}
        </span>
        <span className="ml-auto flex items-center gap-3 text-[14px] font-normal text-muted">
          {node.stale > 0 && <span className="text-stale">{node.stale} stale on main</span>}
          {flagged > 0 && <span className="text-stale">{plural(flagged, "STALE flag")}</span>}
          <span>{plural(node.count, "decision")}</span>
        </span>
      </div>
      {node.decisions.map((d) => (
        <DecisionRow key={d.id} d={d} repo={repo} open={open} depth={depth} node={node.path} />
      ))}
      {node.children.map((c) => (
        <Node key={c.path} node={c} repo={repo} open={open} depth={depth + 1} />
      ))}
    </>
  );
}

/** The tree with only the decisions that match, counts redone, empty folders dropped. */
function prune(node: PlacedNode, keep: (d: Row, path: string) => boolean): PlacedNode | null {
  const decisions = node.decisions.filter((d) => keep(d, node.path));
  const children = node.children.map((c) => prune(c, keep)).filter((c) => c !== null);
  const count = decisions.length + children.reduce((n, c) => n + c.count, 0);
  if (count === 0) return null;
  const stale =
    decisions.filter((d) => d.status === "stale").length +
    children.reduce((n, c) => n + c.stale, 0);
  return { ...node, decisions, children, count, stale };
}

function Bar({ parts }: { parts: [number, string][] }) {
  const total = parts.reduce((n, [v]) => n + v, 0);
  return (
    <div className="my-2.5 flex h-2 overflow-hidden rounded bg-unkbg">
      {parts.map(([v, color], i) => (
        <i key={i} className={`block ${color}`} style={{ width: `${total ? (v / total) * 100 : 0}%` }} />
      ))}
    </div>
  );
}

function Rows({ rows }: { rows: [ReactNode, number, string?][] }) {
  return (
    <dl className="mt-2 grid grid-cols-[1fr_auto] gap-x-3 gap-y-0.5 text-[14px]">
      {rows.map(([label, n, tone], i) => (
        <div key={i} className="contents">
          <dt className="text-muted">{label}</dt>
          <dd className={`text-right tabular-nums ${n > 0 && tone ? tone : ""}`}>{n}</dd>
        </div>
      ))}
    </dl>
  );
}

function Stat({ value, label, alert = false, children, testId }: {
  value: ReactNode;
  label: string;
  alert?: boolean;
  children?: ReactNode;
  testId?: string;
}) {
  return (
    <Card className={alert ? "border-staleline! bg-stalebg!" : ""}>
      <div className="text-[15px] font-medium">{label}</div>
      <div
        data-testid={testId}
        className={`mt-1 text-[34px] leading-none font-semibold tabular-nums ${alert ? "text-stale" : ""}`}
      >
        {value}
      </div>
      {children}
    </Card>
  );
}

/** Stale on main comes first: it is already true. Otherwise say what an open PR would do. */
function Banner({ repo, onMain, flags }: {
  repo: string;
  onMain: DecisionSummary[];
  flags: FlagRecord[];
}) {
  const review = (id: string) => (
    <Link href={decisionHref(repo, id)} className={buttonClass("danger")}>
      Review it
    </Link>
  );
  if (onMain.length > 0) {
    const d = onMain[0];
    return (
      <StaleBanner
        title={`${plural(onMain.length, "decision")} went stale on main`}
        actions={review(d.id)}
      >
        The {kindLabel(d.kind)} <code>{d.snippet}</code> depended on something that is no longer
        true, so it might not be needed anymore.
      </StaleBanner>
    );
  }
  const first = flags[0];
  const prs = new Set(flags.map((f) => f.pr_number));
  const who = prs.size === 1 ? `PR #${first.pr_number}` : `${prs.size} open PRs`;
  const n = new Set(flags.map((f) => f.decision.id)).size;
  return (
    <StaleBanner
      title={`${who} would make ${plural(n, "decision")} stale`}
      actions={review(first.decision.id)}
    >
      The {kindLabel(first.decision.kind)} <code>{first.decision.snippet}</code> depends on{" "}
      {first.assumption ? <>&quot;{first.assumption.statement}&quot;</> : "something this PR changes"}.
      PR #{first.pr_number} makes that false, so once it merges the {kindLabel(first.decision.kind)}{" "}
      might not be needed.
    </StaleBanner>
  );
}

export default async function Overview({
  params,
  searchParams,
}: {
  params: Promise<{ owner: string; name: string }>;
  searchParams: Promise<Record<string, string | string[] | undefined>>;
}) {
  const { owner, name } = await params;
  // a repeated param (?q=a&q=b) arrives as an array: take the first, never crash on it
  const raw = await searchParams;
  const one = (v: string | string[] | undefined) => (Array.isArray(v) ? v[0] : v);
  const sp = { q: one(raw.q), kind: one(raw.kind), show: one(raw.show), error: one(raw.error) };
  const repo = `${owner}/${name}`;
  await assertView(repo);
  const [stats, apiTree, flags, decisions] = await Promise.all([
    getStats(repo),
    getTree(repo),
    getFlags(repo),
    listDecisions(repo),
  ]);
  const open = openFlags(flags);
  // module-level decisions sit on their folder, not on the file (spec 03)
  const tree = placeModules(apiTree, decisions);

  const all: DecisionSummary[] = [];
  const walk = (n: PlacedNode) => {
    all.push(...n.decisions);
    n.children.forEach(walk);
  };
  walk(tree);
  const onMain = all.filter((d) => d.status === "stale");
  const staleFlags = flags.filter((f) => f.state === "open" && f.kind === "stale");
  const alert = onMain.length > 0 || staleFlags.length > 0;
  const a = stats.assumptions;
  const tracked = a.holding + a.broken + a.unknown;
  // count what is still live, like the nav badge and the Missing reasons page: the stats
  // endpoint also counts retired and superseded decisions
  const live = decisions.filter((d) => d.status !== "retired" && d.status !== "superseded");
  const withReason = live.filter((d) => d.reason).length;
  const noReason = live.length - withReason;
  const kindCounts = new Map<string, number>();
  for (const d of live) kindCounts.set(d.kind, (kindCounts.get(d.kind) ?? 0) + 1);
  const kinds = [...kindCounts].sort((x, y) => y[1] - x[1]);
  // up to five kinds by name; past that, four and the rest summed, so no count hides
  const kindRows: [string, number][] = kinds
    .slice(0, kinds.length > 5 ? 4 : 5)
    .map(([k, n]) => [sentence(kindLabel(k)), n]);
  if (kinds.length > 5) {
    kindRows.push(["Other kinds", kinds.slice(4).reduce((sum, [, n]) => sum + n, 0)]);
  }

  // filters: plain GET params, so a filtered view is a link you can share
  const q = (sp.q ?? "").trim().toLowerCase();
  const kind = kinds.some(([k]) => k === sp.kind) ? sp.kind : undefined;
  const show: Show = SHOW.some(([k]) => k === sp.show) ? (sp.show as Show) : "all";
  const keep = (d: Row, path: string) =>
    (!kind || d.kind === kind) &&
    (show !== "attention" || d.status === "stale" || open.stale.has(d.id) || open.undo.has(d.id)) &&
    (show !== "noreason" || !d.reason) &&
    (show !== "pending" || d.status === "pending") &&
    (!q ||
      [d.snippet, d.reason, d.origin, d.symbol, path].some((t) => t?.toLowerCase().includes(q)));
  const filtering = Boolean(q || kind || show !== "all");
  const shown = filtering ? prune(tree, keep) : tree;
  const href = (next: Show) => {
    const p = new URLSearchParams();
    if (sp.q) p.set("q", sp.q);
    if (kind) p.set("kind", kind);
    if (next !== "all") p.set("show", next);
    const s = p.toString();
    return `/${repo}${s ? `?${s}` : ""}`;
  };

  return (
    <>
      <ErrorNote message={sp.error} />
      {alert && <Banner repo={repo} onMain={onMain} flags={staleFlags} />}

      <div className="grid grid-cols-4 gap-4">
        <Stat
          label="Needs an answer"
          value={toActOn(flags, onMain.length)}
          alert={alert}
          testId="stale-count"
        >
          <Rows
            rows={[
              ["Stale on main", onMain.length, "text-stale"],
              ["Made stale by an open PR", staleFlags.length, "text-stale"],
              ["Changed by an open PR", stats.open_flags.undo],
            ]}
          />
          <Link href={`/${repo}/inbox`} className="mt-2 inline-block text-[14px]">
            Open the inbox
          </Link>
        </Stat>
        <Stat label="Decisions found" value={live.length}>
          <Rows rows={kindRows} />
        </Stat>
        <Stat
          label="Have a reason"
          value={
            <>
              {withReason}
              <span className="text-[17px] font-normal text-muted"> of {live.length}</span>
            </>
          }
        >
          <Bar parts={[[withReason, "bg-ok"], [noReason, "bg-unkbg"]]} />
          <div className="text-[14px] text-muted">
            {noReason === 0 ? (
              "Every decision has one."
            ) : (
              <>
                We couldn&apos;t find why {plural(noReason, "line was", "lines were")} written.{" "}
                <Link href={`/${repo}/reasons`}>Add the missing reasons</Link>
              </>
            )}
          </div>
        </Stat>
        <Stat label="Assumptions checked" value={tracked}>
          <Bar parts={[[a.holding, "bg-ok"], [a.broken, "bg-stale"], [a.unknown, "bg-[#b6bdc9]"]]} />
          <Rows
            rows={[
              ["Holding", a.holding],
              ["Broken", a.broken, "text-stale"],
              ["Can't tell", a.unknown],
              ["Waiting for approval", a.pending],
            ]}
          />
        </Stat>
      </div>

      <SectionTitle
        aside={
          filtering && shown
            ? `Showing ${shown.count} of ${tree.count}, grouped by file`
            : "Grouped by file"
        }
      >
        Decisions
      </SectionTitle>

      <form
        method="get"
        action={`/${repo}`}
        role="search"
        className="mb-3 flex flex-wrap items-center gap-2.5"
      >
        <input
          type="search"
          name="q"
          defaultValue={sp.q ?? ""}
          placeholder="Search code, reasons or authors"
          aria-label="Search decisions"
          className="w-[300px] rounded-md border border-line bg-card px-3 py-1.5"
        />
        <select
          name="kind"
          defaultValue={kind ?? ""}
          aria-label="Kind"
          className="w-[190px] rounded-md border border-line bg-card px-2 py-1.5"
        >
          <option value="">All kinds</option>
          {kinds.map(([k, n]) => (
            <option key={k} value={k}>
              {kindLabel(k)} ({n})
            </option>
          ))}
        </select>
        {show !== "all" && <input type="hidden" name="show" value={show} />}
        <button className={buttonClass()}>Search</button>
        <div className="ml-auto flex gap-1.5" role="group" aria-label="Show">
          {SHOW.map(([key, label]) => (
            <Link
              key={key}
              href={href(key)}
              aria-current={key === show ? "true" : undefined}
              className={`rounded-full border px-3 py-1 text-[14px] whitespace-nowrap ${
                key === show ? "border-ink bg-ink text-bg" : "border-line bg-card text-muted"
              }`}
            >
              {label}
            </Link>
          ))}
        </div>
      </form>

      <Card className="overflow-hidden p-0!">
        {tree.count === 0 && (
          <div className="px-5 py-4 text-muted">
            No decisions yet. Run <code>dt scan</code> on a checkout, or push to main with the
            Action installed.
          </div>
        )}
        {tree.count > 0 && !shown && (
          <div className="px-5 py-4 text-muted">
            Nothing matches. <Link href={`/${repo}`}>Clear the filters</Link>
          </div>
        )}
        {shown?.decisions.map((d) => (
          <DecisionRow key={d.id} d={d} repo={repo} open={open} depth={0} node={shown.path} />
        ))}
        {shown &&
          shown.children.map((c) => (
            <Node key={c.path} node={c} repo={repo} open={open} depth={0} />
          ))}
      </Card>
    </>
  );
}

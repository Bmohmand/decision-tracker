import Link from "next/link";
import type { ReactNode } from "react";

import { Badge, buttonClass, Card, ErrorNote, SectionTitle, StaleBanner } from "@/components/ui";
import { getFlags, getStats, getTree } from "@/lib/api";
import type { DecisionSummary, FlagRecord, TreeNode } from "@/lib/api";
import { decisionHref, firstLine, kindLabel, openFlags, plural, sentence, toActOn } from "@/lib/format";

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
  const status = <Badge tone={d.status === "approved" ? "ok" : "unk"}>{d.status}</Badge>;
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

function DecisionRow({ d, repo, open, depth }: {
  d: DecisionSummary;
  repo: string;
  open: Open;
  depth: number;
}) {
  const flagged = open.stale.has(d.id);
  const stale = d.status === "stale" || flagged;
  return (
    <Link
      href={decisionHref(repo, d.id)}
      data-testid="decision-row"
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
        <code className="min-w-0 break-all">{d.snippet}</code>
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

function flagCount(node: TreeNode, open: Open): number {
  const here = node.decisions.filter((d) => open.stale.has(d.id)).length;
  return Object.values(node.children).reduce((n, c) => n + flagCount(c, open), here);
}

function Node({ node, repo, open, depth }: {
  node: TreeNode;
  repo: string;
  open: Open;
  depth: number;
}) {
  const isDir = Object.keys(node.children).length > 0;
  const flagged = flagCount(node, open);
  return (
    <>
      <div
        className={`flex items-center gap-2 border-t border-line py-2.5 pr-5 first:border-t-0 ${
          depth === 0 ? "bg-soft font-semibold" : "font-medium"
        }`}
        style={{ paddingLeft: 18 + depth * 22 }}
      >
        <span className="font-mono text-[14px]">
          {node.name}
          {isDir ? "/" : ""}
        </span>
        <span className="ml-auto flex items-center gap-3 text-[14px] font-normal text-muted">
          {node.stale > 0 && <span className="text-stale">{node.stale} stale on main</span>}
          {flagged > 0 && <span className="text-stale">{plural(flagged, "STALE flag")}</span>}
          <span>{plural(node.count, "decision")}</span>
        </span>
      </div>
      {node.decisions.map((d) => (
        <DecisionRow key={d.id} d={d} repo={repo} open={open} depth={depth} />
      ))}
      {Object.values(node.children).map((c) => (
        <Node key={c.path} node={c} repo={repo} open={open} depth={depth + 1} />
      ))}
    </>
  );
}

/** The tree with only the decisions that match, counts redone, empty folders dropped. */
function prune(node: TreeNode, keep: (d: DecisionSummary, path: string) => boolean): TreeNode | null {
  const decisions = node.decisions.filter((d) => keep(d, node.path));
  const children: Record<string, TreeNode> = {};
  for (const [k, c] of Object.entries(node.children)) {
    const p = prune(c, keep);
    if (p) children[k] = p;
  }
  const count = decisions.length + Object.values(children).reduce((n, c) => n + c.count, 0);
  if (count === 0) return null;
  const stale =
    decisions.filter((d) => d.status === "stale").length +
    Object.values(children).reduce((n, c) => n + c.stale, 0);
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
  searchParams: Promise<{ q?: string; kind?: string; show?: string; error?: string }>;
}) {
  const { owner, name } = await params;
  const sp = await searchParams;
  const repo = `${owner}/${name}`;
  const [stats, tree, flags] = await Promise.all([getStats(repo), getTree(repo), getFlags(repo)]);
  const open = openFlags(flags);

  const all: DecisionSummary[] = [];
  const walk = (n: TreeNode) => {
    all.push(...n.decisions);
    Object.values(n.children).forEach(walk);
  };
  walk(tree);
  const onMain = all.filter((d) => d.status === "stale");
  const staleFlags = flags.filter((f) => f.state === "open" && f.kind === "stale");
  const alert = onMain.length > 0 || staleFlags.length > 0;
  const a = stats.assumptions;
  const tracked = a.holding + a.broken + a.unknown;
  const noReason = stats.decisions - stats.with_reason;
  const kinds = Object.entries(stats.by_kind).sort((x, y) => y[1] - x[1]);

  // filters: plain GET params, so a filtered view is a link you can share
  const q = (sp.q ?? "").trim().toLowerCase();
  const kind = kinds.some(([k]) => k === sp.kind) ? sp.kind : undefined;
  const show: Show = SHOW.some(([k]) => k === sp.show) ? (sp.show as Show) : "all";
  const keep = (d: DecisionSummary, path: string) =>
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
        <Stat label="Decisions found" value={stats.decisions}>
          <Rows rows={kinds.slice(0, 4).map(([k, n]) => [sentence(kindLabel(k)), n])} />
          {kinds.length > 4 && (
            <div className="text-[14px] text-muted">and {plural(kinds.length - 4, "other kind")}</div>
          )}
        </Stat>
        <Stat
          label="Have a reason"
          value={
            <>
              {stats.with_reason}
              <span className="text-[17px] font-normal text-muted"> of {stats.decisions}</span>
            </>
          }
        >
          <Bar parts={[[stats.with_reason, "bg-ok"], [noReason, "bg-unkbg"]]} />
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
        <div className="ml-auto flex gap-1.5" aria-label="Show">
          {SHOW.map(([key, label]) => (
            <Link
              key={key}
              href={href(key)}
              aria-current={key === show ? "true" : undefined}
              className={`rounded-full border px-3 py-1 text-[14px] whitespace-nowrap ${
                key === show ? "border-ink bg-ink text-white" : "border-line bg-card text-muted"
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
          <DecisionRow key={d.id} d={d} repo={repo} open={open} depth={0} />
        ))}
        {shown &&
          Object.values(shown.children).map((c) => (
            <Node key={c.path} node={c} repo={repo} open={open} depth={0} />
          ))}
      </Card>
    </>
  );
}

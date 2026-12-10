import Link from "next/link";

import { Badge, buttonClass, Card, SectionTitle, StaleBanner } from "@/components/ui";
import { getFlags, getStats, getTree } from "@/lib/api";
import type { DecisionSummary, FlagRecord, TreeNode } from "@/lib/api";
import { decisionHref, firstLine, kindLabel, openFlags, plural } from "@/lib/format";

type Open = ReturnType<typeof openFlags>;

// Stale on main is the decision's status. An open PR only raises a STALE flag, and the
// decision keeps its status on main until that PR merges (spec 01).
function StatusBadge({ d, open }: { d: DecisionSummary; open: Open }) {
  if (d.status === "stale") return <Badge tone="stale">STALE</Badge>;
  const status = <Badge tone={d.status === "approved" ? "ok" : "unk"}>{d.status}</Badge>;
  const stale = open.stale.get(d.id);
  if (stale) {
    return (
      <>
        <Badge tone="stale">STALE in PR #{stale.pr_number}</Badge>
        {status}
      </>
    );
  }
  const undo = open.undo.get(d.id);
  if (undo) return <Badge tone="undo">PR #{undo.pr_number} changes it</Badge>;
  return status;
}

function DecisionRow({ d, repo, open, depth }: {
  d: DecisionSummary;
  repo: string;
  open: Open;
  depth: number;
}) {
  const stale = d.status === "stale" || open.stale.has(d.id);
  return (
    <Link
      href={decisionHref(repo, d.id)}
      data-testid="decision-row"
      className={`flex items-center gap-2 border-t border-line py-1.5 pr-4 text-ink ${
        stale ? "bg-stalebg" : "hover:bg-soft"
      }`}
      style={{ paddingLeft: 38 + depth * 22 }}
    >
      <span className="w-[150px] flex-none truncate text-muted" title={d.symbol ?? undefined}>
        {kindLabel(d.kind)}
        {d.symbol ? ` · ${d.symbol}()` : ""}
      </span>
      <code className="max-w-[260px] flex-none truncate">{d.snippet}</code>
      <span className={`flex-1 truncate ${d.reason ? "text-muted" : "text-undo"}`}>
        {/* the reason reads struck through once it no longer holds on main, and underlined
            in red while an open PR only questions it */}
        <span
          className={
            !d.reason
              ? ""
              : d.status === "stale"
                ? "text-ink line-through decoration-stale decoration-[1.5px]"
                : stale
                  ? "text-ink underline decoration-stale decoration-wavy decoration-1 underline-offset-[3px]"
                  : ""
          }
        >
          {d.reason ? firstLine(d.reason) : "no reason recorded"}
        </span>
        {d.reason && d.origin ? ` · ${d.origin}` : ""}
      </span>
      <StatusBadge d={d} open={open} />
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
  const marks = [
    node.stale > 0 && `${node.stale} stale`,
    flagged > 0 && plural(flagged, "STALE flag"),
  ].filter(Boolean);
  return (
    <>
      <div
        className={`flex items-center gap-2 border-t border-line py-1.5 pr-4 first:border-t-0 ${
          depth === 0 ? "bg-soft font-semibold" : "font-medium"
        }`}
        style={{ paddingLeft: 16 + depth * 22 }}
      >
        {node.name}
        {isDir ? "/" : ""}
        <span className="ml-auto flex items-center gap-2 font-normal text-muted">
          {marks.length > 0 && (
            <>
              <span className="inline-block size-2 rounded-full bg-stale" />
              <span>{marks.join(" · ")} ·</span>
            </>
          )}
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

function Bar({ parts }: { parts: [number, string][] }) {
  const total = parts.reduce((n, [v]) => n + v, 0);
  return (
    <div className="my-2 flex h-2 overflow-hidden rounded bg-unkbg">
      {parts.map(([v, color], i) => (
        <i key={i} className={`block ${color}`} style={{ width: `${total ? (v / total) * 100 : 0}%` }} />
      ))}
    </div>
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
        title={
          onMain.length === 1 ? "1 decision is stale on main" : `${onMain.length} decisions are stale on main`
        }
        actions={review(d.id)}
      >
        Something the {kindLabel(d.kind)} <code>{d.snippet}</code> relied on is no longer true, so
        it may no longer be needed.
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
      The {kindLabel(first.decision.kind)} <code>{first.decision.snippet}</code>{" "}
      {first.assumption ? <>relies on &quot;{first.assumption.statement}&quot;</> : "relies on something"}.
      PR #{first.pr_number} (open) makes that false, so if it merges the{" "}
      {kindLabel(first.decision.kind)} may no longer be needed.
    </StaleBanner>
  );
}

export default async function Overview({
  params,
}: {
  params: Promise<{ owner: string; name: string }>;
}) {
  const { owner, name } = await params;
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
  // stale on main or flagged STALE by an open PR, each decision once (the nav count too)
  const toAnswer = new Set([...onMain.map((d) => d.id), ...staleFlags.map((f) => f.decision.id)])
    .size;
  const a = stats.assumptions;
  const tracked = a.holding + a.broken + a.unknown;
  const noReason = stats.decisions - stats.with_reason;
  const kinds = Object.entries(stats.by_kind).sort((x, y) => y[1] - x[1]);

  return (
    <>
      {alert && <Banner repo={repo} onMain={onMain} flags={staleFlags} />}

      <div className="grid grid-cols-4 gap-3">
        <Card className={alert ? "border-staleline! bg-stalebg!" : ""}>
          <div
            data-testid="stale-count"
            className={`text-[26px] leading-tight font-semibold ${alert ? "text-stale" : ""}`}
          >
            {toAnswer}
          </div>
          <div className="text-muted">stale {toAnswer === 1 ? "decision" : "decisions"} to answer</div>
          <div className="text-xs text-muted">
            {onMain.length} on main · {plural(staleFlags.length, "open STALE flag")} ·{" "}
            {plural(stats.open_flags.undo, "open UNDO flag")}
          </div>
        </Card>
        <Card>
          <div className="text-[26px] leading-tight font-semibold">{stats.decisions}</div>
          <div className="text-muted">decisions tracked</div>
          <div className="text-xs text-muted">
            {kinds.map(([k, n]) => `${n} ${kindLabel(k)}`).join(" · ")}
          </div>
        </Card>
        <Card>
          <div className="text-[26px] leading-tight font-semibold">
            {stats.with_reason}{" "}
            <span className="text-sm font-normal text-muted">of {stats.decisions}</span>
          </div>
          <div className="text-muted">have a recorded reason</div>
          <Bar parts={[[stats.with_reason, "bg-ok"], [noReason, "bg-unkbg"]]} />
          <div className="text-xs text-muted">
            {noReason === 0 ? "every decision has one" : `${noReason} unknown: ask the author`}
          </div>
        </Card>
        <Card>
          <div className="text-[26px] leading-tight font-semibold">{tracked}</div>
          <div className="text-muted">{tracked === 1 ? "assumption" : "assumptions"}, on main</div>
          <Bar parts={[[a.holding, "bg-ok"], [a.broken, "bg-stale"], [a.unknown, "bg-[#b6bdc9]"]]} />
          <div className="text-xs text-muted">
            {a.holding} holding · {a.broken} broken · {a.unknown} unknown
            {a.pending > 0 && ` · ${plural(a.pending, "pending proposal")}`}
          </div>
        </Card>
      </div>

      <SectionTitle>Decisions, where they live in the code</SectionTitle>
      <Card className="p-0!">
        {tree.count === 0 && <div className="px-4 py-3 text-muted">No decisions found yet.</div>}
        {tree.decisions.map((d) => (
          <DecisionRow key={d.id} d={d} repo={repo} open={open} depth={0} />
        ))}
        {Object.values(tree.children).map((c) => (
          <Node key={c.path} node={c} repo={repo} open={open} depth={0} />
        ))}
      </Card>
    </>
  );
}

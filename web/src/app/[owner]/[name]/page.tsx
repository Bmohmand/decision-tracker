import Link from "next/link";

import { Badge, buttonClass, Card, SectionTitle, StaleBanner } from "@/components/ui";
import { getFlags, getStats, getTree } from "@/lib/api";
import type { DecisionSummary, FlagRecord, TreeNode } from "@/lib/api";
import { decisionHref, firstLine, kindLabel, openFlags, plural } from "@/lib/format";

type Open = ReturnType<typeof openFlags>;

function StatusBadge({ d, open }: { d: DecisionSummary; open: Open }) {
  if (d.status === "stale" || open.stale.has(d.id)) return <Badge tone="stale">STALE</Badge>;
  const undo = open.undo.get(d.id);
  if (undo) return <Badge tone="undo">PR #{undo.pr_number} changes it</Badge>;
  return <Badge tone={d.status === "approved" ? "ok" : "unk"}>{d.status}</Badge>;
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
        {d.reason ? firstLine(d.reason) : "no reason recorded"}
        {d.reason && d.origin ? ` · ${d.origin}` : ""}
      </span>
      <StatusBadge d={d} open={open} />
    </Link>
  );
}

function staleCount(node: TreeNode, open: Open): number {
  const here = node.decisions.filter((d) => d.status === "stale" || open.stale.has(d.id)).length;
  return Object.values(node.children).reduce((n, c) => n + staleCount(c, open), here);
}

function Node({ node, repo, open, depth }: {
  node: TreeNode;
  repo: string;
  open: Open;
  depth: number;
}) {
  const isDir = Object.keys(node.children).length > 0;
  const stale = staleCount(node, open);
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
          {stale > 0 && (
            <>
              <span className="inline-block size-2 rounded-full bg-stale" />
              <span>{stale} stale ·</span>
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

function Banner({ repo, staleIds, first }: {
  repo: string;
  staleIds: string[];
  first: FlagRecord | undefined;
}) {
  const n = staleIds.length;
  return (
    <StaleBanner
      title={n === 1 ? "1 decision is stale" : `${n} decisions are stale`}
      actions={
        <Link href={decisionHref(repo, staleIds[0])} className={buttonClass("danger")}>
          Review it
        </Link>
      }
    >
      {first?.assumption ? (
        <>
          The {kindLabel(first.decision.kind)} <code>{first.decision.snippet}</code> relied on
          &quot;{first.assumption.statement}&quot;. PR #{first.pr_number} makes that false, so it
          may no longer be needed.
        </>
      ) : (
        <>Something a decision relied on is no longer true on main.</>
      )}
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
  const staleIds = all.filter((d) => d.status === "stale" || open.stale.has(d.id)).map((d) => d.id);
  const a = stats.assumptions;
  const tracked = a.holding + a.broken + a.unknown;
  const noReason = stats.decisions - stats.with_reason;
  const kinds = Object.entries(stats.by_kind).sort((x, y) => y[1] - x[1]);

  return (
    <>
      {staleIds.length > 0 && (
        <Banner repo={repo} staleIds={staleIds} first={open.stale.get(staleIds[0])} />
      )}

      <div className="grid grid-cols-4 gap-3">
        <Card className={staleIds.length ? "border-staleline! bg-stalebg!" : ""}>
          <div
            data-testid="stale-count"
            className={`text-[26px] leading-tight font-semibold ${staleIds.length ? "text-stale" : ""}`}
          >
            {staleIds.length}
          </div>
          <div className="text-muted">stale {staleIds.length === 1 ? "decision" : "decisions"}</div>
          <div className="text-xs text-muted">
            {stats.open_flags.undo === 0
              ? "no open PR undoes a decision"
              : `${plural(stats.open_flags.undo, "PR change")} ${
                  stats.open_flags.undo === 1 ? "undoes" : "undo"
                } a decision`}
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
          <div className="text-muted">{tracked === 1 ? "assumption" : "assumptions"} on main</div>
          <Bar parts={[[a.holding, "bg-ok"], [a.broken, "bg-stale"], [a.unknown, "bg-[#b6bdc9]"]]} />
          <div className="text-xs text-muted">
            {a.holding} holding · {a.broken} broken · {a.unknown} unknown
            {a.pending > 0 && ` · ${a.pending} waiting for approval`}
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

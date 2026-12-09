import Link from "next/link";

import { dismissFlag } from "@/app/actions";
import { Badge, buttonClass, ErrorNote, Ticks } from "@/components/ui";
import { getFlags } from "@/lib/api";
import type { FlagRecord } from "@/lib/api";
import { decisionHref, detailText, evidence, firstLine, kindLabel, shortSha, when } from "@/lib/format";

const TABS = [
  ["open", "All open", (f: FlagRecord) => f.state === "open"],
  ["stale", "Stale", (f: FlagRecord) => f.state === "open" && f.kind === "stale"],
  ["undo", "Undo", (f: FlagRecord) => f.state === "open" && f.kind === "undo"],
  ["closed", "Resolved", (f: FlagRecord) => f.state !== "open"],
] as const;

function Why({ flag }: { flag: FlagRecord }) {
  const d = flag.decision;
  if (!d.reason) return <div className="text-undo">No reason recorded for this decision.</div>;
  const source = [d.origin, d.reason_source].filter(Boolean).join(", ");
  return (
    <div className="text-muted">
      Why it exists: {firstLine(d.reason)}
      {source && ` (${source})`}
    </div>
  );
}

function Flag({ flag, repo, back }: { flag: FlagRecord; repo: string; back: string }) {
  const d = flag.decision;
  const stale = flag.kind === "stale";
  const where = `${d.path}:${d.line}`;
  const before = evidence(detailText(flag, "before"));
  const after = evidence(detailText(flag, "after"));
  const change = detailText(flag, "detail");
  return (
    <div
      data-testid={`flag-${flag.kind}`}
      className={`mb-2 flex items-start gap-3.5 rounded-lg border bg-card px-3.5 py-3 ${
        stale ? "border-l-[5px] border-staleline border-l-stale" : "border-line"
      }`}
    >
      <div className="w-[58px] flex-none text-center">
        <Badge tone={stale ? "stale" : "undo"}>{stale ? "STALE" : "UNDO"}</Badge>
      </div>
      <div className="min-w-0 flex-1">
        <div className="font-semibold">
          {stale ? (
            <>
              The {kindLabel(d.kind)} <code>{d.snippet}</code> may no longer be needed
            </>
          ) : change ? (
            <Ticks text={change} />
          ) : (
            <>
              <code>{d.snippet}</code> was changed
            </>
          )}
          <span className="font-normal text-muted">
            {" "}
            · {where}
            {stale && " · not touched by this PR"}
          </span>
        </div>
        {stale && flag.assumption && (
          <div>
            Relied on: <b>{flag.assumption.statement}</b>.
            {before && after && (
              <>
                {" "}
                Was <code>{before}</code>, this PR makes it <code>{after}</code>.
              </>
            )}
          </div>
        )}
        <Why flag={flag} />
        {flag.state !== "open" && (
          <div className="text-muted">
            {flag.state}
            {flag.resolved_by && ` by ${flag.resolved_by}`}
          </div>
        )}
      </div>
      <div className="flex flex-none items-center gap-2 whitespace-nowrap">
        <Link href={decisionHref(repo, d.id)} className={buttonClass("plain", true)}>
          View decision
        </Link>
        {flag.state === "open" && stale && (
          <Link href={decisionHref(repo, d.id)} className={buttonClass("danger", true)}>
            Resolve
          </Link>
        )}
        {flag.state === "open" && !stale && (
          <form action={dismissFlag}>
            <input type="hidden" name="id" value={flag.id} />
            <input type="hidden" name="back" value={back} />
            <button className={buttonClass("plain", true)}>Dismiss</button>
          </form>
        )}
      </div>
    </div>
  );
}

export default async function Inbox({
  params,
  searchParams,
}: {
  params: Promise<{ owner: string; name: string }>;
  searchParams: Promise<{ show?: string; error?: string }>;
}) {
  const { owner, name } = await params;
  const { show, error } = await searchParams;
  const repo = `${owner}/${name}`;
  const back = `/${repo}/inbox`;
  const flags = await getFlags(repo);
  const tab = TABS.find((t) => t[0] === show) ?? TABS[0];
  const shown = flags.filter(tab[2]);

  // the API returns newest first; keep that order for the PR groups
  const prs = new Map<number, FlagRecord[]>();
  for (const f of shown) prs.set(f.pr_number, [...(prs.get(f.pr_number) ?? []), f]);

  return (
    <>
      <h1 className="mb-1 text-xl font-semibold">Stale inbox</h1>
      <p className="mb-4 text-muted">
        Flags from PR checks, newest first. STALE: something a decision relied on changed. UNDO:
        the decision&apos;s own line changed.
      </p>
      <ErrorNote message={error} />
      <div className="mb-3.5 flex gap-1.5">
        {TABS.map(([key, label, match]) => (
          <Link
            key={key}
            href={key === "open" ? back : `${back}?show=${key}`}
            className={`rounded-full border px-3 py-0.5 ${
              key === tab[0] ? "border-ink bg-ink text-white" : "border-line bg-card text-muted"
            }`}
          >
            {label} {flags.filter(match).length}
          </Link>
        ))}
      </div>
      {shown.length === 0 && <p className="text-muted">Nothing here.</p>}
      {[...prs].map(([number, group]) => {
        const title = detailText(group[0], "pr_title");
        const head = detailText(group[0], "head");
        return (
          <section key={number} className="mb-4" data-testid="pr-group">
            <div className="mb-2 flex items-baseline gap-2.5">
              <b className="text-[15px]">
                PR #{number}
                {title && ` · ${title}`}
              </b>
              <span className="text-muted">
                {head && `${shortSha(head)} · `}flagged {when(group[0].created_at)}
              </span>
              <a
                href={`https://github.com/${repo}/pull/${number}`}
                className="ml-auto text-[12.5px]"
              >
                Open PR
              </a>
            </div>
            {/* STALE first: it is the one nobody would have noticed */}
            {[...group]
              .sort((x, y) => Number(y.kind === "stale") - Number(x.kind === "stale"))
              .map((f) => (
                <Flag key={f.id} flag={f} repo={repo} back={back} />
              ))}
          </section>
        );
      })}
    </>
  );
}

import { assertView } from "@/lib/access";
import Link from "next/link";

import { dismissFlag } from "@/app/actions";
import { Badge, buttonClass, ErrorNote, PageTitle, Ticks } from "@/components/ui";
import { getFlags, listDecisions } from "@/lib/api";
import type { FlagRecord } from "@/lib/api";
import { writesEnabled } from "@/lib/auth";
import { decisionHref, evidence, firstLine, kindLabel, when } from "@/lib/format";

const TABS = [
  ["open", "All open", (f: FlagRecord) => f.state === "open"],
  ["stale", "Stale", (f: FlagRecord) => f.state === "open" && f.kind === "stale"],
  ["undo", "Undo", (f: FlagRecord) => f.state === "open" && f.kind === "undo"],
  ["closed", "Resolved", (f: FlagRecord) => f.state !== "open"],
] as const;

function Why({ flag }: { flag: FlagRecord }) {
  const d = flag.decision;
  if (!d.reason) return <div className="text-undo">No reason recorded.</div>;
  const source = [d.origin, d.reason_source].filter(Boolean).join(", ");
  return (
    <div className="text-muted">
      Reason: {firstLine(d.reason)}
      {source && ` (${source})`}
    </div>
  );
}

function Flag({
  flag,
  repo,
  back,
  canWrite,
}: {
  flag: FlagRecord;
  repo: string;
  back: string;
  canWrite: boolean;
}) {
  const d = flag.decision;
  const stale = flag.kind === "stale";
  const where = `${d.path}:${d.line}`;
  const before = evidence(flag.detail?.before ?? null);
  const after = evidence(flag.detail?.after ?? null);
  const change = flag.detail?.detail;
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
        </div>
        <div className="text-[14px] text-muted">
          <span className="font-mono">{where}</span>
          {stale && ", not touched by this PR"}
        </div>
        {stale && flag.assumption && (
          <div>
            Depends on <b>{flag.assumption.statement}</b>.
            {before && after && (
              <>
                {" "}
                Before this PR: {before}. After: {after}.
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
        {canWrite && flag.state === "open" && stale && (
          <Link href={decisionHref(repo, d.id)} className={buttonClass("primary", true)}>
            Resolve
          </Link>
        )}
        {canWrite && flag.state === "open" && !stale && (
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
  await assertView(repo);
  const back = `/${repo}/inbox`;
  const canWrite = writesEnabled();
  const [flags, onMain] = await Promise.all([getFlags(repo), listDecisions(repo, "stale")]);
  const tab = TABS.find((t) => t[0] === show) ?? TABS[0];
  const shown = flags.filter(tab[2]);

  // the API returns newest first; keep that order for the PR groups
  const prs = new Map<number, FlagRecord[]>();
  for (const f of shown) prs.set(f.pr_number, [...(prs.get(f.pr_number) ?? []), f]);

  return (
    <>
      <PageTitle
        lead={
          <>
            Everything waiting on a person, newest first. <b>STALE</b> means something a decision
            depends on changed. <b>UNDO</b> means a PR changed the decision&apos;s own line.
          </>
        }
      >
        Inbox
      </PageTitle>
      <ErrorNote message={error} />
      <div className="mb-3.5 flex gap-1.5">
        {TABS.map(([key, label, match]) => (
          <Link
            key={key}
            href={key === "open" ? back : `${back}?show=${key}`}
            className={`rounded-full border px-3 py-0.5 ${
              key === tab[0] ? "border-ink bg-ink text-bg" : "border-line bg-card text-muted"
            }`}
          >
            {/* a decision stale on main has no flag, but it is the first thing to answer */}
            {label}{" "}
            {flags.filter(match).length + (key === "open" || key === "stale" ? onMain.length : 0)}
          </Link>
        ))}
      </div>
      {(tab[0] === "open" || tab[0] === "stale") && (
        <section className="mb-4" data-testid="stale-on-main">
          <div className="mb-2 flex items-baseline gap-2.5">
            <b className="text-[16px]">Stale on main</b>
            <span className="text-muted">a merged change broke something these depend on</span>
          </div>
          {onMain.length === 0 ? (
            <p className="rounded-lg border border-dashed border-line px-3.5 py-2.5 text-muted">
              Nothing is stale on main. If a PR that breaks an assumption merges, the decision
              shows up here.
            </p>
          ) : (
            onMain.map((d) => (
              <div
                key={d.id}
                className="mb-2 flex items-center gap-3.5 rounded-lg border border-l-[5px] border-staleline border-l-stale bg-card px-3.5 py-3"
              >
                <Badge tone="stale">STALE</Badge>
                <div className="min-w-0 flex-1">
                  <span className="font-semibold">
                    The {kindLabel(d.kind)} <code>{d.snippet}</code> may no longer be needed
                  </span>
                  <span className="block font-mono text-[14px] text-muted">
                    {d.path}:{d.line}
                  </span>
                </div>
                <Link href={decisionHref(repo, d.id)} className={buttonClass("primary", true)}>
                  {canWrite ? "Resolve" : "View decision"}
                </Link>
              </div>
            ))
          )}
        </section>
      )}
      {shown.length === 0 && tab[0] !== "stale" && <p className="text-muted">Nothing in this tab.</p>}
      {[...prs].map(([number, group]) => {
        const title = group[0].detail?.pr_title;
        return (
          <section key={number} className="mb-4" data-testid="pr-group">
            <div className="mb-2 flex items-baseline gap-2.5">
              <b className="text-[16px]">
                PR #{number}
                {title && `: ${title}`}
              </b>
              <span className="text-muted">flagged {when(group[0].created_at)}</span>
              <a
                href={`https://github.com/${repo}/pull/${number}`}
                className="ml-auto text-[14px]"
              >
                Open on GitHub
              </a>
            </div>
            {/* STALE first: it is the one nobody would have noticed */}
            {[...group]
              .sort((x, y) => Number(y.kind === "stale") - Number(x.kind === "stale"))
              .map((f) => (
                <Flag key={f.id} flag={f} repo={repo} back={back} canWrite={canWrite} />
              ))}
          </section>
        );
      })}
    </>
  );
}

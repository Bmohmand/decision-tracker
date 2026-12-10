import Link from "next/link";
import type { ReactNode } from "react";

import { Card } from "@/components/ui";
import { getFlags, getStats, listDecisions, listRepos } from "@/lib/api";
import { plural, toActOn } from "@/lib/format";

const SOURCE = "https://github.com/Bmohmand/decision-tracker";

const WORKFLOW = `on:
  pull_request:
  push:
    branches: [main]
permissions:
  contents: read
  pull-requests: write
  issues: write
jobs:
  check:
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@v4
        with:
          fetch-depth: 0
      - uses: Bmohmand/decision-tracker@v1
        with:
          database-url: \${{ secrets.DATABASE_URL }}`;

const STEPS: [string, ReactNode][] = [
  [
    "Find the decisions",
    <>
      On each push to main it scans for lines written on purpose: version pins, skipped tests,
      tuning constants, lint suppressions and HACK or NOTE comments.
    </>,
  ],
  [
    "Record why",
    <>
      The reason comes from a comment on the line or the commit that added it. If neither says,
      it shows up as missing so someone can fill it in.
    </>,
  ],
  [
    "Check what it depends on",
    <>
      An assumption like &quot;botocore is below 1.31&quot; becomes a check: plain code that
      answers true, false or can&apos;t tell at any commit. A person approves each one.
    </>,
  ],
  [
    "Comment on the PR",
    <>
      If a PR edits the line, the comment says <b>UNDO</b>. If it makes an assumption false
      without touching the line, it says <b className="text-stale">STALE</b>.
    </>,
  ],
];

/** The STALE part of the comment the bot posted on the demo's botocore PR, word for word
 *  (Bmohmand/decision-tracker-demo#2). The full comment also lists the UNDO flag on botocore
 *  itself. */
function SampleComment() {
  return (
    <figure className="overflow-hidden rounded-lg border border-line bg-card text-[14.5px] shadow-[0_1px_0_rgba(23,37,31,0.04)]">
      <figcaption className="flex items-center gap-2 border-b border-line bg-soft px-4 py-2.5 text-[14px] text-muted">
        <span className="inline-block size-5 rounded-full bg-band" aria-hidden />
        <span>
          <b className="text-ink">decision-tracker</b> on{" "}
          <a href="https://github.com/Bmohmand/decision-tracker-demo/pull/2">
            PR #2, Upgrade botocore to 1.31.0
          </a>{" "}
          (excerpt)
        </span>
      </figcaption>
      <div className="space-y-2 px-5 py-4">
        <div className="font-semibold">1 past decision(s) this PR makes stale</div>
        <div>
          <b className="text-stale">STALE version pin</b> at <code>requirements.txt:3</code>:{" "}
          <code>urllib3&lt;2</code>
        </div>
        <ul className="space-y-1 pl-5 text-muted [&>li]:list-disc">
          <li>assumed: botocore is below 1.31</li>
          <li>was: botocore declared ==1.29.0 in requirements.txt; assumption &lt;1.31</li>
          <li>now: botocore declared ==1.31.0 in requirements.txt; assumption &lt;1.31</li>
          <li>
            why it was made:{" "}
            <span className="text-ink line-through decoration-stale decoration-[1.5px]">
              Pin urllib3&lt;2: botocore 1.29 breaks on urllib3 2.0
            </span>{" "}
            <i>(commit 94314ba)</i>
          </li>
          <li>decided by: Alice Chen</li>
          <li>the decision may no longer be needed: keep, supersede or retire it</li>
        </ul>
      </div>
    </figure>
  );
}

async function RepoRow({ full }: { full: string }) {
  const [stats, flags, all] = await Promise.all([getStats(full), getFlags(full), listDecisions(full)]);
  const staleOnMain = all.filter((d) => d.status === "stale").length;
  const act = toActOn(flags, staleOnMain);
  const missing = stats.decisions - stats.with_reason;
  return (
    <Link
      href={`/${full}`}
      className="flex items-center gap-6 border-t border-line px-5 py-3.5 text-ink first:border-t-0 hover:bg-soft"
    >
      <span className="font-mono text-[15px] font-medium">{full}</span>
      <span className="ml-auto text-[14px] text-muted">{plural(stats.decisions, "decision")}</span>
      <span className="w-[150px] text-[14px] text-muted">
        {missing === 0 ? "all have a reason" : `${missing} missing a reason`}
      </span>
      <span className={`w-[140px] text-right text-[14px] ${act > 0 ? "text-stale" : "text-muted"}`}>
        {act === 0 ? "nothing to answer" : `${act} to answer`}
      </span>
    </Link>
  );
}

export default async function Home() {
  const repos = await listRepos();
  return (
    <>
      <header className="bg-band text-bandink">
        <div className="mx-auto flex max-w-[1200px] items-center px-8 py-4">
          <span className="text-[16px] font-bold tracking-tight">decision-tracker</span>
          <a href={SOURCE} className="ml-auto text-[15px] text-bandmuted hover:text-bandink">
            Source on GitHub
          </a>
        </div>
      </header>

      <main className="mx-auto max-w-[1200px] px-8 pb-20">
        <section className="grid grid-cols-[1fr_520px] items-center gap-14 py-16">
          <div>
            <h1 className="text-[44px] leading-[1.08] font-semibold tracking-[-0.02em]">
              Keep track of why your code is the way it is.
            </h1>
            <p className="mt-5 max-w-[560px] text-[18px] leading-relaxed text-muted">
              decision-tracker is a GitHub Action. It finds the lines in a repo that were written
              on purpose, records why, and comments on a pull request when a change undoes one of
              them or quietly breaks the reason behind it.
            </p>
            <div className="mt-7 flex items-center gap-5 text-[15.5px]">
              {repos[0] && (
                <Link
                  href={`/${repos[0].full_name}`}
                  className="rounded-md border border-accent bg-accent px-4 py-2 font-medium text-white"
                >
                  Open {repos[0].full_name}
                </Link>
              )}
              <a href="#setup">Add it to a repo</a>
            </div>
          </div>
          <SampleComment />
        </section>

        <section className="border-t border-line pt-10">
          <h2 className="text-[22px] font-semibold">How it works</h2>
          <ol className="mt-5 grid grid-cols-4 gap-5">
            {STEPS.map(([title, body], i) => (
              <li key={title}>
                <div className="font-mono text-[14px] text-muted">{i + 1}</div>
                <div className="mt-1 text-[16.5px] font-semibold">{title}</div>
                <p className="mt-1.5 text-[15px] text-muted">{body}</p>
              </li>
            ))}
          </ol>
        </section>

        <section className="mt-14 border-t border-line pt-10">
          <h2 className="text-[22px] font-semibold">Repositories</h2>
          {repos.length === 0 ? (
            <Card className="mt-4 text-muted">
              Nothing has been scanned yet. Run <code>dt scan</code> on a checkout, or{" "}
              <code>python scripts/seed_dashboard.py</code> for the demo data.
            </Card>
          ) : (
            <Card className="mt-4 overflow-hidden p-0!">
              {repos.map((r) => (
                <RepoRow key={r.full_name} full={r.full_name} />
              ))}
            </Card>
          )}
        </section>

        <section id="setup" className="mt-14 grid grid-cols-[1fr_560px] gap-14 border-t border-line pt-10">
          <div>
            <h2 className="text-[22px] font-semibold">Add it to a repo</h2>
            <p className="mt-3 text-muted">
              Add this workflow as <code>.github/workflows/decision-tracker.yml</code> and set a{" "}
              <code>DATABASE_URL</code> secret pointing at Postgres. The first push to main
              records what&apos;s already there. After that, every PR gets checked.
            </p>
            <p className="mt-3 text-muted">
              To answer flags with comments like <code>/still-valid</code> or{" "}
              <code>/approve</code>, also add the comment-commands workflow from the README. It runs
              from your default branch, never from the PR.
            </p>
            <p className="mt-3 text-muted">
              Coding agents can ask the same questions before they commit. Add the MCP server to
              Claude Code with{" "}
              <code>claude mcp add decision-tracker -- python -m decision_tracker.mcp_server</code>,
              and it can look up why a line exists or check a change first.
            </p>
            <p className="mt-3 text-muted">
              More in the <a href={`${SOURCE}#readme`}>README</a>.
            </p>
          </div>
          <pre className="overflow-x-auto rounded-lg bg-band px-5 py-4 font-mono text-[13.5px] leading-relaxed text-bandink">
            {WORKFLOW}
          </pre>
        </section>
      </main>
    </>
  );
}

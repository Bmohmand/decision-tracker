import Link from "next/link";
import type { ReactNode } from "react";

import { authConfigured } from "@/auth";
import { Account } from "@/components/account";
import { Mark } from "@/components/sidebar";
import { exampleRepo } from "@/lib/access";
import { getFlags, listDecisions } from "@/lib/api";
import { viewer } from "@/lib/auth";
import { toActOn } from "@/lib/format";

const SOURCE = "https://github.com/Bmohmand/decision-tracker";
const DEMO_PR = "https://github.com/Bmohmand/decision-tracker-demo/pull/2";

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

/** A window frame for product shots. */
function Frame({ title, children, className = "" }: {
  title: ReactNode;
  children: ReactNode;
  className?: string;
}) {
  return (
    <div
      className={`overflow-hidden rounded-xl border border-line2 bg-card shadow-[0_30px_80px_-20px_rgba(0,0,0,0.8),0_0_0_1px_rgba(255,255,255,0.02)] ${className}`}
    >
      <div className="flex items-center gap-2 border-b border-line px-4 py-2.5 text-[13px] text-muted">
        <span className="flex gap-1.5" aria-hidden>
          <i className="size-2.5 rounded-full bg-[#2a2d33]" />
          <i className="size-2.5 rounded-full bg-[#2a2d33]" />
          <i className="size-2.5 rounded-full bg-[#2a2d33]" />
        </span>
        <span className="ml-2 truncate">{title}</span>
      </div>
      {children}
    </div>
  );
}

/** The hero: the botocore PR from the demo repo, its diff, and the comment the bot posted on it
 *  (word for word, Bmohmand/decision-tracker-demo#2). */
function PullRequestShot() {
  return (
    <Frame title="Bmohmand/decision-tracker-demo · Pull request #2">
      <div className="px-6 pt-5 pb-6">
        <div className="flex items-center gap-3">
          <h3 className="text-[20px] font-semibold text-ink">
            Upgrade botocore to 1.31.0 <span className="font-normal text-faint">#2</span>
          </h3>
          <span className="rounded-full bg-[#173a26] px-2.5 py-0.5 text-[12.5px] font-medium text-ok">
            Open
          </span>
        </div>
        <p className="mt-1 text-[13.5px] text-muted">
          coding-agent wants to merge 1 commit into <code>main</code>. Routine dependency bump:
          nothing else changes.
        </p>

        <div className="mt-5 grid grid-cols-[minmax(0,0.85fr)_minmax(0,1.15fr)] gap-5">
          <div className="overflow-hidden rounded-lg border border-line font-mono text-[12.5px] leading-[22px]">
            <div className="border-b border-line bg-raised px-3 py-1.5 text-muted">requirements.txt</div>
            <div className="px-3 text-faint">&nbsp;&nbsp;fastapi==0.115.0</div>
            <div className="px-3 text-faint">&nbsp;&nbsp;httpx==0.27.0</div>
            <div className="px-3 text-muted">&nbsp;&nbsp;urllib3&lt;2</div>
            <div className="bg-[#2a1214] px-3 text-[#f6a3a5]">- botocore==1.29.0</div>
            <div className="bg-[#10251a] px-3 text-[#8fe0b5]">+ botocore==1.31.0</div>
            <div className="px-3 pb-2 text-faint">&nbsp;</div>
          </div>

          <div className="rounded-lg border border-line bg-raised p-4 text-[13.5px]">
            <div className="mb-2 flex items-center gap-2 text-[12.5px] text-muted">
              <span className="grid size-5 place-items-center rounded bg-[#1c1e22] text-ink">
                <Mark className="size-3.5" />
              </span>
              <b className="font-medium text-ink">decision-tracker</b> commented · checked in 7s
            </div>
            <div className="font-semibold text-ink">1 past decision(s) this PR makes stale</div>
            <div className="mt-1.5">
              <span className="rounded bg-stale px-1.5 py-px text-[11.5px] font-bold text-white">STALE</span>{" "}
              version pin at <code>requirements.txt:3</code> <code>urllib3&lt;2</code>
            </div>
            <ul className="mt-2 space-y-1 text-muted">
              <li>assumed: botocore is below 1.31</li>
              <li>now: botocore declared ==1.31.0</li>
              <li>
                why it was made:{" "}
                <span className="text-ink line-through decoration-stale decoration-2">
                  botocore 1.29 breaks on urllib3 2.0
                </span>
              </li>
              <li>decided by: Alice Chen</li>
            </ul>
          </div>
        </div>
      </div>
    </Frame>
  );
}

const STEPS: [string, string][] = [
  [
    "Find",
    "On each push to main it reads the repo for lines written on purpose: version pins, skipped tests, tuning constants, lint suppressions, HACK and NOTE comments.",
  ],
  [
    "Record why",
    "The reason comes from a comment on the line or the commit that added it. When neither says, the line shows up as missing a reason so someone who knows can fill it in.",
  ],
  [
    "Check",
    "What has to stay true becomes a check, like \"botocore is below 1.31\". It's plain code, so the same commit always gets the same answer, and a person approves every one.",
  ],
  [
    "Flag",
    "A PR that edits the line gets UNDO. A PR that makes the reason false, without touching the line, gets STALE. One comment, updated on every push.",
  ],
];

function Surface({ title, body, children }: { title: string; body: string; children: ReactNode }) {
  return (
    <div className="flex flex-col overflow-hidden rounded-xl border border-line bg-card">
      <div className="h-[188px] border-b border-line bg-[#0b0c0e] p-5">{children}</div>
      <div className="p-5">
        <h3 className="text-[16px] font-semibold text-ink">{title}</h3>
        <p className="mt-1.5 text-[14px] text-muted">{body}</p>
      </div>
    </div>
  );
}

function Row({ tone, label, code, why }: { tone: string; label: string; code: string; why: string }) {
  return (
    <div className="flex items-center gap-2.5 border-t border-line py-2 first:border-t-0">
      <span className={`w-[52px] flex-none rounded px-1 text-center text-[10.5px] font-bold ${tone}`}>{label}</span>
      <code className="flex-none">{code}</code>
      <span className="truncate text-[12.5px] text-faint">{why}</span>
    </div>
  );
}

async function ExampleNumbers({ repo }: { repo: string }) {
  const data = await Promise.all([getFlags(repo), listDecisions(repo)]).catch(() => null);
  if (!data) return null;
  const [flags, all] = data;
  const live = all.filter((d) => d.status !== "retired" && d.status !== "superseded");
  const act = toActOn(flags, live.filter((d) => d.status === "stale").length);
  return (
    <p className="mt-2 text-[14px] text-muted tabular-nums">
      Right now: {live.length} decisions, {live.filter((d) => d.reason).length} with a known
      reason, {act} waiting on an answer.
    </p>
  );
}

export default async function Home() {
  const example = exampleRepo();
  const me = await viewer();
  return (
    <div className="bg-bg">
      <header className="sticky top-0 z-10 border-b border-line bg-[#08090acc] backdrop-blur">
        <div className="mx-auto flex max-w-[1180px] items-center gap-8 px-8 py-3">
          <Link href="/" className="flex items-center gap-2 text-[15px] font-semibold text-ink hover:no-underline">
            <Mark className="size-5 text-ink" />
            decision-tracker
          </Link>
          <nav className="flex gap-6 text-[14px]">
            <a href="#how" className="text-muted hover:text-ink hover:no-underline">How it works</a>
            <a href="#where" className="text-muted hover:text-ink hover:no-underline">Where it shows up</a>
            <a href="#setup" className="text-muted hover:text-ink hover:no-underline">Set up</a>
            <a href={SOURCE} className="text-muted hover:text-ink hover:no-underline">GitHub</a>
          </nav>
          <div className="ml-auto flex items-center gap-3">
            {me?.via !== "github" && (
              <Account login={null} via={null} canSignIn={authConfigured()} compact />
            )}
            <Link
              href="/app"
              className="rounded-md bg-ink px-3 py-1.5 text-[13.5px] font-medium text-bg hover:no-underline"
            >
              Open app
            </Link>
          </div>
        </div>
      </header>

      <main className="mx-auto max-w-[1180px] px-8">
        <section className="pt-24 pb-14">
          <h1 className="max-w-[860px] text-[58px] leading-[1.04] font-semibold tracking-[-0.035em] text-ink">
            Know when a pull request breaks the reason behind your code.
          </h1>
          <p className="mt-6 max-w-[620px] text-[18px] leading-relaxed text-muted">
            decision-tracker finds the lines in a repo that were written on purpose, records why,
            and comments on the pull request when a change undoes one, or quietly makes its reason
            false.
          </p>
          <div className="mt-8 flex items-center gap-3">
            {example && (
              <Link
                href={`/${example}`}
                className="rounded-md bg-ink px-4 py-2 text-[14.5px] font-medium text-bg hover:no-underline"
              >
                See the live example
              </Link>
            )}
            <a
              href="#setup"
              className="rounded-md border border-line2 bg-raised px-4 py-2 text-[14.5px] font-medium text-ink hover:no-underline"
            >
              Add it to a repo
            </a>
          </div>
        </section>

        <section aria-label="An example pull request" className="pb-24">
          <PullRequestShot />
          <p className="mt-4 text-[13.5px] text-faint">
            The pin was there because botocore 1.29 broke on urllib3 2.0. This PR never touches
            the pin, so a reviewer wouldn&apos;t see it.{" "}
            <a href={DEMO_PR}>The real PR on GitHub</a>
          </p>
        </section>

        <section id="how" className="scroll-mt-20 border-t border-line py-20">
          <h2 className="max-w-[640px] text-[36px] leading-tight font-semibold tracking-[-0.03em] text-ink">
            How it works
          </h2>
          <p className="mt-3 max-w-[600px] text-[16px] text-muted">
            Four steps, each plain code. The LLM only helps suggest reasons and checks, and nothing
            it suggests counts until a person approves it.
          </p>
          <ol className="mt-12 grid grid-cols-4 gap-6">
            {STEPS.map(([title, body], i) => (
              <li key={title} className="border-t border-line2 pt-4">
                <div className="font-mono text-[12.5px] text-faint">0{i + 1}</div>
                <div className="mt-2 text-[17px] font-semibold text-ink">{title}</div>
                <p className="mt-2 text-[14px] leading-relaxed text-muted">{body}</p>
              </li>
            ))}
          </ol>
        </section>

        <section id="where" className="scroll-mt-20 border-t border-line py-20">
          <h2 className="text-[36px] leading-tight font-semibold tracking-[-0.03em] text-ink">
            Where it shows up
          </h2>
          <div className="mt-10 grid grid-cols-3 gap-5">
            <Surface
              title="On the pull request"
              body="One comment per PR, before review. Answer it in a reply: /still-valid, /retire, /supersede or /assume. Your GitHub login is what gets recorded."
            >
              <div className="text-[12.5px]">
                <div className="mb-2 font-semibold text-ink">2 past decision(s) this PR may undo</div>
                <Row tone="bg-undo text-black" label="UNDO" code="RETRY_TIMEOUT_S" why="p99 is 30s in settlement windows" />
                <Row tone="bg-undo text-black" label="UNDO" code="urllib3<2" why="botocore 1.29 breaks on urllib3 2" />
                <Row tone="bg-stale text-white" label="STALE" code="urllib3<2" why="botocore is now 1.31" />
              </div>
            </Surface>
            <Surface
              title="Before an agent commits"
              body="A commit hook and an MCP server let Claude Code ask why a line exists, and check a change before it's committed."
            >
              <div className="font-mono text-[12px] leading-[20px] text-muted">
                <div>
                  <span className="text-faint">$</span> git commit -m &quot;bump botocore&quot;
                </div>
                <div className="mt-1 text-stale">decision-tracker: 1 decision goes stale</div>
                <div>&nbsp;&nbsp;urllib3&lt;2 relies on</div>
                <div>&nbsp;&nbsp;&quot;botocore is below 1.31&quot;</div>
                <div>&nbsp;&nbsp;decided by Alice Chen</div>
                <div className="mt-1 text-faint">commit stopped. Keep it, or say why.</div>
              </div>
            </Surface>
            <Surface
              title="In the dashboard"
              body="Every decision in a repo, why it was made, what it depends on, and its history. Plus a list of the lines nobody has explained yet."
            >
              <div className="text-[12.5px]">
                <div className="mb-2 flex gap-4 text-muted">
                  <span>
                    <b className="text-[18px] font-semibold text-ink">7</b> decisions
                  </span>
                  <span>
                    <b className="text-[18px] font-semibold text-stale">1</b> stale
                  </span>
                  <span>
                    <b className="text-[18px] font-semibold text-ink">2</b> missing a reason
                  </span>
                </div>
                <Row tone="bg-okbg text-ok" label="HOLDS" code="RETRY_TIMEOUT_S = 37" why="inline comment" />
                <Row tone="bg-stale text-white" label="STALE" code="urllib3<2" why="commit 94314ba" />
                <Row tone="bg-unkbg text-unk" label="NO WHY" code="fastapi==0.115.0" why="ask Alice Chen" />
              </div>
            </Surface>
          </div>
        </section>

        <section id="setup" className="scroll-mt-20 grid grid-cols-[1fr_560px] gap-14 border-t border-line py-20">
          <div>
            <h2 className="text-[36px] leading-tight font-semibold tracking-[-0.03em] text-ink">
              Add it to a repo
            </h2>
            <p className="mt-4 text-[15.5px] text-muted">
              Add this workflow as <code>.github/workflows/decision-tracker.yml</code> and a{" "}
              <code>DATABASE_URL</code> secret pointing at Postgres. The first push to main records
              what&apos;s already there. After that, every PR gets checked.
            </p>
            <p className="mt-3 text-[15.5px] text-muted">
              To answer flags in PR comments, also add the comment-commands workflow from the{" "}
              <a href={`${SOURCE}#readme`}>README</a>. For Claude Code:{" "}
              <code>claude mcp add decision-tracker -- python -m decision_tracker.mcp_server</code>
            </p>
            {example && (
              <div className="mt-8 rounded-xl border border-line bg-card p-5">
                <div className="text-[15px] font-semibold text-ink">Live example</div>
                <p className="mt-1 text-[14px] text-muted">
                  A small payments repo with real history, and two open PRs the bot has commented on.
                </p>
                <ExampleNumbers repo={example} />
                <Link href={`/${example}`} className="mt-3 inline-block text-[14px]">
                  Open {example}
                </Link>
              </div>
            )}
          </div>
          <pre className="overflow-x-auto rounded-xl border border-line bg-card px-5 py-4 font-mono text-[13px] leading-relaxed text-muted">
            {WORKFLOW}
          </pre>
        </section>
      </main>

      <footer className="border-t border-line">
        <div className="mx-auto flex max-w-[1180px] items-center gap-6 px-8 py-8 text-[13px] text-faint">
          <span className="flex items-center gap-2">
            <Mark className="size-4 text-muted" />
            decision-tracker
          </span>
          <span>CS146S, Autumn 2026. Bahram Mohmand and Noah Sabbavarapu.</span>
          <a href={SOURCE} className="ml-auto text-faint hover:text-ink">
            Source on GitHub
          </a>
        </div>
      </footer>
    </div>
  );
}

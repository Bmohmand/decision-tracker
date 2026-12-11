import { assertView } from "@/lib/access";
import Link from "next/link";

import { Badge, Card, PageTitle, SectionTitle } from "@/components/ui";

// PREVIEW (demo branch, not on main): team rules are decisions a person writes down that are
// not one line of code (an ADR, a CLAUDE.md rule). Each keeps its reason, is enforced on every
// PR by a check or by an agent reviewing the PR against it, and is superseded or retired like
// any other decision. The data below is fixed for the demo; nothing here is stored yet.

type Result = { pr: number; title: string; verdict: "holds" | "breaks"; note: string };

type Rule = {
  id: string;
  title: string;
  why: string;
  decidedBy: string;
  date: string;
  enforcedBy: "check" | "agent review";
  how: string;
  onMain: "holds" | "breaks";
  prs: Result[];
  status: "active" | "superseded";
  supersededBy?: string;
  supersedes?: string;
};

const RULES: Rule[] = [
  {
    id: "R-1",
    title: "Every call to example-pay goes through payments/client.py",
    why: "Retries and the 37 s timeout for example-pay's settlement windows live in the client. A direct call skips both, and a refund can be sent twice.",
    decidedBy: "Bob Okafor",
    date: "Nov 18",
    enforcedBy: "check",
    how: "semgrep: no requests.$METHOD(...) to example-pay outside payments/client.py",
    onMain: "holds",
    prs: [
      { pr: 1, title: "Dependency cleanup", verdict: "holds", note: "No new calls outside the client." },
      { pr: 2, title: "Upgrade botocore to 1.31.0", verdict: "holds", note: "Touches requirements.txt only." },
    ],
    status: "active",
  },
  {
    id: "R-2",
    title: "Dependency upgrades go in their own PR, one package at a time",
    why: "When the urllib3 2.0 upgrade broke botocore, it shipped with four other bumps and took a day to bisect (incident #41).",
    decidedBy: "Alice Chen",
    date: "Nov 22",
    enforcedBy: "agent review",
    how: "A review agent reads each PR against the rule and its reason, and says whether it holds. It cannot approve; a person answers.",
    onMain: "holds",
    prs: [
      {
        pr: 1,
        title: "Dependency cleanup",
        verdict: "breaks",
        note: "Bumps urllib3 and changes RETRY_TIMEOUT_S in the same PR: one dependency change mixed with a behaviour change. Split it, or answer /still-valid R-2 with why.",
      },
      { pr: 2, title: "Upgrade botocore to 1.31.0", verdict: "holds", note: "One package, nothing else." },
    ],
    status: "active",
    supersedes: "R-0",
  },
  {
    id: "R-0",
    title: "Pin every dependency exactly (==)",
    why: "Reproducible builds before we had a lockfile.",
    decidedBy: "Alice Chen",
    date: "Sep 3",
    enforcedBy: "check",
    how: "pattern: every line in requirements.txt uses ==",
    onMain: "breaks",
    prs: [],
    status: "superseded",
    supersededBy: "R-2",
  },
];

function Verdict({ v }: { v: "holds" | "breaks" }) {
  return v === "holds" ? <Badge tone="ok">holds</Badge> : <Badge tone="stale">breaks it</Badge>;
}

function RuleCard({ r, repo }: { r: Rule; repo: string }) {
  const superseded = r.status === "superseded";
  return (
    <Card className={`mb-4 ${superseded ? "opacity-60" : ""}`}>
      <div className="flex flex-wrap items-center gap-2.5">
        <span className="font-mono text-[13px] text-muted">{r.id}</span>
        <span className="text-[17px] font-semibold">{r.title}</span>
        {superseded ? (
          <Badge tone="unk">superseded by {r.supersededBy}</Badge>
        ) : (
          <Badge tone={r.enforcedBy === "check" ? "ok" : "undo"}>
            {r.enforcedBy === "check" ? "enforced by a check" : "enforced by agent review"}
          </Badge>
        )}
      </div>
      <blockquote className="mt-3 border-l-[3px] border-line bg-soft px-3.5 py-2 text-[15px]">
        {r.why}
      </blockquote>
      <div className="mt-2 text-[14px] text-muted">
        Decided by {r.decidedBy}, {r.date}
        {r.supersedes && <> · supersedes {r.supersedes}</>}
      </div>
      <div className="mt-3 text-[14px]">
        <span className="font-medium">How it&apos;s enforced: </span>
        <span className="text-muted">{r.how}</span>
      </div>
      {!superseded && (
        <dl className="mt-3 grid grid-cols-[120px_90px_1fr] items-start gap-x-3 gap-y-2 text-[14px]">
          <dt className="text-muted">main</dt>
          <dd>
            <Verdict v={r.onMain} />
          </dd>
          <dd className="text-muted">Checked on every push to main.</dd>
          {r.prs.map((p) => (
            <div key={p.pr} className="contents">
              <dt>
                <Link href={`/${repo}/inbox`}>PR #{p.pr}</Link>
              </dt>
              <dd>
                <Verdict v={p.verdict} />
              </dd>
              <dd className="text-muted">{p.note}</dd>
            </div>
          ))}
        </dl>
      )}
    </Card>
  );
}

export default async function TeamRules({ params }: { params: Promise<{ owner: string; name: string }> }) {
  const { owner, name } = await params;
  const repo = `${owner}/${name}`;
  await assertView(repo);
  const active = RULES.filter((r) => r.status === "active");
  const old = RULES.filter((r) => r.status !== "active");
  return (
    <>
      <PageTitle
        lead={
          <>
            Decisions that aren&apos;t one line of code: the rules in an ADR or a CLAUDE.md. Each
            keeps its reason and who decided it, is enforced on every PR by a check or by an agent
            reading the PR against it, and is superseded or retired like any other decision.
          </>
        }
      >
        Team rules <Badge tone="undo">preview</Badge>
      </PageTitle>
      <SectionTitle aside={<span className="text-[14px] text-muted">{active.length} active</span>}>
        Active
      </SectionTitle>
      {active.map((r) => (
        <RuleCard key={r.id} r={r} repo={repo} />
      ))}
      <SectionTitle>Superseded</SectionTitle>
      {old.map((r) => (
        <RuleCard key={r.id} r={r} repo={repo} />
      ))}
    </>
  );
}

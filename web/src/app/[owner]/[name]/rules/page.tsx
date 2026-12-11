import { assertView } from "@/lib/access";
import { getRules, type Rule } from "@/lib/api";
import Link from "next/link";

import { Badge, Card, PageTitle, SectionTitle } from "@/components/ui";

// PREVIEW (demo branch, not on main): team rules are decisions a person writes down that are
// not one line of code (an ADR, a CLAUDE.md rule). Each keeps its reason, is enforced on every
// PR by a check or by an agent reviewing the PR against it, and is superseded or retired like
// any other decision. The data below is fixed for the demo; nothing here is stored yet.

const SAMPLE_WHEN = "2026-11-22T00:00:00+00:00";

// Shown only when the API has no rules endpoint (the production API runs main). Same rules
// that scripts/demo_rules.py writes through the real API.
const SAMPLE: Rule[] = [
  {
    id: "R-2",
    title: "Every call to example-pay goes through payments/client.py",
    why: "Retries and the 37 s timeout for example-pay's settlement windows live in the client. A direct call skips both, and a refund can be sent twice.",
    decided_by: "bob-okafor",
    decided_at: SAMPLE_WHEN,
    enforced_by: "check",
    check: {
      forbid: "requests\\.(get|post|put|patch|delete)\\(",
      files: "*.py",
      allowed: ["payments/client.py"],
    },
    status: "active",
    supersedes: null,
    superseded_by: null,
    reviews: [
      {
        pr: 1,
        verdict: "breaks",
        note: 'payments/refunds.py: resp = requests.post(f"{EXAMPLE_PAY}/refunds", json=body)',
        reviewer: "decision-tracker",
        by: "check",
        at: SAMPLE_WHEN,
      },
      {
        pr: 2,
        verdict: "holds",
        note: "no added line breaks it",
        reviewer: "decision-tracker",
        by: "check",
        at: SAMPLE_WHEN,
      },
    ],
  },
  {
    id: "R-3",
    title: "Dependency upgrades go in their own PR, one package at a time",
    why: "The urllib3 2.0 upgrade that broke botocore shipped with four other bumps and took a day to bisect (incident #41). Supersedes exact pins now that we have a lockfile.",
    decided_by: "alice-chen",
    decided_at: SAMPLE_WHEN,
    enforced_by: "agent",
    check: null,
    status: "active",
    supersedes: "R-1",
    superseded_by: null,
    reviews: [
      {
        pr: 1,
        verdict: "breaks",
        note: "Bumps urllib3 and changes RETRY_TIMEOUT_S and refund code in the same PR. Split the upgrade out, or answer why it has to ship together.",
        reviewer: "claude-agent",
        by: "agent",
        at: SAMPLE_WHEN,
      },
      {
        pr: 2,
        verdict: "holds",
        note: "One package (botocore), nothing else changes.",
        reviewer: "claude-agent",
        by: "agent",
        at: SAMPLE_WHEN,
      },
    ],
  },
  {
    id: "R-1",
    title: "Pin every dependency exactly (==)",
    why: "Reproducible builds, before we had a lockfile.",
    decided_by: "alice-chen",
    decided_at: "2026-09-03T00:00:00+00:00",
    enforced_by: "agent",
    check: null,
    status: "superseded",
    supersedes: null,
    superseded_by: "R-3",
    reviews: [],
  },
];

function day(iso: string): string {
  return new Date(iso).toLocaleDateString("en-US", {
    month: "short",
    day: "numeric",
  });
}

function Verdict({ v }: { v: "holds" | "breaks" }) {
  return v === "holds" ? (
    <Badge tone="ok">holds</Badge>
  ) : (
    <Badge tone="stale">breaks it</Badge>
  );
}

function RuleCard({ r, repo }: { r: Rule; repo: string }) {
  const superseded = r.status === "superseded";
  const how =
    r.enforced_by === "check" && r.check
      ? `Check on every PR: no added line in ${r.check.files} matches /${r.check.forbid}/` +
        (r.check.allowed?.length
          ? ` (except ${r.check.allowed.join(", ")})`
          : "")
      : "Agent review: the coding agent reads each PR against this rule and its why, and records a verdict over MCP. It can't approve; a person answers.";
  return (
    <Card className={`mb-4 ${superseded ? "opacity-60" : ""}`}>
      <div className="flex flex-wrap items-center gap-2.5">
        <span className="font-mono text-[13px] text-muted">{r.id}</span>
        <span className="text-[17px] font-semibold">{r.title}</span>
        {superseded ? (
          <Badge tone="unk">superseded by {r.superseded_by}</Badge>
        ) : (
          <Badge tone={r.enforced_by === "check" ? "ok" : "undo"}>
            {r.enforced_by === "check"
              ? "enforced by a check"
              : "enforced by agent review"}
          </Badge>
        )}
      </div>
      <blockquote className="mt-3 border-l-[3px] border-line bg-soft px-3.5 py-2 text-[15px]">
        {r.why}
      </blockquote>
      <div className="mt-2 text-[14px] text-muted">
        Decided by {r.decided_by}, {day(r.decided_at)}
        {r.supersedes && <> · supersedes {r.supersedes}</>}
      </div>
      <div className="mt-3 text-[14px]">
        <span className="font-medium">How it&apos;s enforced: </span>
        <span className="text-muted">{how}</span>
      </div>
      {!superseded && (r.reviews ?? []).length > 0 && (
        <dl className="mt-3 grid grid-cols-[70px_90px_1fr] items-start gap-x-3 gap-y-2 text-[14px]">
          {(r.reviews ?? []).map((p) => (
            <div key={p.pr} className="contents">
              <dt>
                <Link href={`/${repo}/inbox`}>PR #{p.pr}</Link>
              </dt>
              <dd>
                <Verdict v={p.verdict} />
              </dd>
              <dd className="text-muted">
                {p.note}{" "}
                <span className="text-[13px]">
                  ({p.by === "check" ? "check" : p.reviewer})
                </span>
              </dd>
            </div>
          ))}
        </dl>
      )}
    </Card>
  );
}

export default async function TeamRules({
  params,
}: {
  params: Promise<{ owner: string; name: string }>;
}) {
  const { owner, name } = await params;
  const repo = `${owner}/${name}`;
  await assertView(repo);
  const live = await getRules(repo);
  const all = live ?? SAMPLE;
  const active = all.filter((r) => r.status === "active");
  const old = all.filter((r) => r.status !== "active");
  return (
    <>
      <PageTitle
        lead={
          <>
            Decisions that aren&apos;t one line of code: the rules in an ADR or
            a CLAUDE.md. Each keeps its reason and who decided it, is enforced
            on every PR by a check or by an agent reading the PR against it, and
            is superseded or retired like any other decision.
          </>
        }
      >
        Team rules <Badge tone="undo">preview</Badge>
      </PageTitle>
      {live === null && (
        <p className="mb-4 text-[14px] text-muted">
          Sample data: this API doesn&apos;t serve rules yet (they&apos;re on
          the demo branch).
        </p>
      )}
      <SectionTitle
        aside={
          <span className="text-[14px] text-muted">{active.length} active</span>
        }
      >
        Active
      </SectionTitle>
      {active.map((r) => (
        <RuleCard key={r.id} r={r} repo={repo} />
      ))}
      {old.length > 0 && <SectionTitle>Superseded</SectionTitle>}
      {old.map((r) => (
        <RuleCard key={r.id} r={r} repo={repo} />
      ))}
    </>
  );
}

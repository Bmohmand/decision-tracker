import { assertView } from "@/lib/access";
import { getRules, type Rule } from "@/lib/api";
import Link from "next/link";

import { Badge, Card, PageTitle, SectionTitle } from "@/components/ui";

// PREVIEW (demo branch, not on main): team rules are decisions a person writes down that are
// not one line of code (an ADR, a CLAUDE.md rule). Each keeps its reason, is enforced on every
// PR by a check or by an agent reviewing the PR against it, and is superseded or retired like
// any other decision. The data below is fixed for the demo; nothing here is stored yet.

const SAMPLE_WHEN = "2026-12-10T00:00:00+00:00";
const REGION =
  "\\b(us|ca|sa|ap)-(east|west|south|north|central|southeast|northeast)-\\d\\b";

// Shown only when the API has no rules endpoint (the production API runs main). The same rules
// scripts/demo_rules.py writes through the real API; the review verdicts here are written by
// hand to show what the LLM pass records.
const SAMPLE: Rule[] = [
  {
    id: "R-2",
    title: "Customer data stays in EU regions",
    why: "Our data processing agreement with EU customers (signed October) requires it. A US region is a contract breach, not a style issue.",
    decided_by: "dana-ruiz",
    decided_at: SAMPLE_WHEN,
    enforced_by: "check",
    check: { forbid: REGION, files: "*", allowed: [] },
    status: "active",
    supersedes: null,
    superseded_by: null,
    reviews: [
      {
        pr: 3,
        verdict: "holds",
        note: "no added line breaks it",
        reviewer: "decision-tracker",
        by: "check",
        at: SAMPLE_WHEN,
        evidence: "",
      },
      {
        pr: 4,
        verdict: "breaks",
        note: 'infra/exports.tf: region = "us-east-1"',
        reviewer: "decision-tracker",
        by: "check",
        at: SAMPLE_WHEN,
        evidence: "",
      },
    ],
  },
  {
    id: "R-3",
    title:
      "Postgres is the system of record; Redis is only a cache we can lose",
    why: "We lost a day of carts when Redis restarted without persistence (incident #52). Anything only in Redis must be fine to lose. Supersedes Postgres-only now that we cache.",
    decided_by: "alice-chen",
    decided_at: SAMPLE_WHEN,
    enforced_by: "review",
    check: null,
    status: "active",
    supersedes: "R-1",
    superseded_by: null,
    reviews: [
      {
        pr: 3,
        verdict: "breaks",
        note: "Carts are now written only to Redis, so a Redis restart loses them; write to Postgres and cache in Redis.",
        reviewer: "llm-review",
        by: "llm",
        at: SAMPLE_WHEN,
        evidence: 'redis.set(f"cart:{cart.id}", cart.json())',
      },
      {
        pr: 4,
        verdict: "holds",
        note: "Redis is read-through in front of the database, so losing it loses nothing.",
        reviewer: "llm-review",
        by: "llm",
        at: SAMPLE_WHEN,
        evidence: "",
      },
    ],
  },
  {
    id: "R-4",
    title: "Schema changes ship as a new migration; never edit a merged one",
    why: "Staging and production drifted apart for a week after someone edited 0004 in place: databases that already ran it never saw the change.",
    decided_by: "bob-okafor",
    decided_at: SAMPLE_WHEN,
    enforced_by: "review",
    check: null,
    status: "active",
    supersedes: null,
    superseded_by: null,
    reviews: [
      {
        pr: 3,
        verdict: "breaks",
        note: "Adds a column by editing 0007, which is already merged; put it in a new migration.",
        reviewer: "llm-review",
        by: "llm",
        at: SAMPLE_WHEN,
        evidence:
          'op.add_column("orders", sa.Column("coupon_code", sa.String(32)))',
      },
      {
        pr: 4,
        verdict: "holds",
        note: "The new table comes in a new migration, 0009.",
        reviewer: "llm-review",
        by: "llm",
        at: SAMPLE_WHEN,
        evidence: "",
      },
    ],
  },
  {
    id: "R-5",
    title: "Webhook handlers must be safe to run twice",
    why: "Noticed while fixing a duplicate refund: the payment provider retries webhooks, and two handlers already skip repeats by event id by hand.",
    decided_by: "",
    decided_at: SAMPLE_WHEN,
    enforced_by: "review",
    check: null,
    status: "pending",
    proposed_by: "coding-agent",
    supersedes: null,
    superseded_by: null,
    reviews: [],
  },
  {
    id: "R-1",
    title: "All persistent data lives in Postgres",
    why: "One database to back up, restore and reason about. ADR 0003.",
    decided_by: "alice-chen",
    decided_at: "2026-09-03T00:00:00+00:00",
    enforced_by: "review",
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
      : "LLM review: no exact check can decide this, so an LLM reads each PR against the rule and its why, and quotes the line it breaks. Its verdict is a flag a person answers, never a block.";
  return (
    <Card className={`mb-4 ${superseded ? "opacity-60" : ""}`}>
      <div className="flex flex-wrap items-center gap-2.5">
        <span className="font-mono text-[13px] text-muted">{r.id}</span>
        <span className="text-[17px] font-semibold">{r.title}</span>
        {r.status === "pending" ? (
          <Badge tone="unk">
            proposed by {r.proposed_by}, waiting for a person
          </Badge>
        ) : superseded ? (
          <Badge tone="unk">superseded by {r.superseded_by}</Badge>
        ) : (
          <Badge tone={r.enforced_by === "check" ? "ok" : "undo"}>
            {r.enforced_by === "check"
              ? "checked by code"
              : "reviewed by an LLM"}
          </Badge>
        )}
      </div>
      <blockquote className="mt-3 border-l-[3px] border-line bg-soft px-3.5 py-2 text-[15px]">
        {r.why}
      </blockquote>
      <div className="mt-2 text-[14px] text-muted">
        {r.status === "pending" ? (
          <>
            Proposed by {r.proposed_by}, {day(r.decided_at)}. Never checked
            until a person approves it.
          </>
        ) : (
          <>
            Decided by {r.decided_by}, {day(r.decided_at)}
            {r.proposed_by && <> · proposed by {r.proposed_by}</>}
          </>
        )}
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
                {p.note}
                {p.evidence ? (
                  <code className="mt-1 block font-mono text-[13px] text-ink">
                    {p.evidence}
                  </code>
                ) : null}{" "}
                <span className="text-[13px]">
                  (
                  {p.by === "check"
                    ? "check"
                    : p.by === "llm"
                      ? "LLM review"
                      : p.reviewer}
                  )
                </span>
              </dd>
            </div>
          ))}
        </dl>
      )}
      {r.status === "active" && (r.reviews ?? []).length === 0 && (
        <p className="mt-3 text-[14px] text-muted">
          No PR reviewed against it yet. Without an API key the LLM pass
          doesn&apos;t run, and the coding agent can record a verdict over MCP
          instead.
        </p>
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
  const proposed = all.filter((r) => r.status === "pending");
  const old = all.filter((r) => r.status === "superseded");
  return (
    <>
      <PageTitle
        lead={
          <>
            Decisions that aren&apos;t one line of code: the rules in an ADR or
            a CLAUDE.md. Each keeps its reason and who decided it. On every PR,
            rules with an exact check run as plain code; the rest go to one LLM
            review that reads the PR against their words. A changed decision is
            a new rule that supersedes the old one.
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
      {proposed.length > 0 && (
        <SectionTitle
          aside={
            <span className="text-[14px] text-muted">proposed by agents</span>
          }
        >
          Waiting for a person
        </SectionTitle>
      )}
      {proposed.map((r) => (
        <RuleCard key={r.id} r={r} repo={repo} />
      ))}
      {old.length > 0 && <SectionTitle>Superseded</SectionTitle>}
      {old.map((r) => (
        <RuleCard key={r.id} r={r} repo={repo} />
      ))}
    </>
  );
}

import { assertView } from "@/lib/access";
import Link from "next/link";

import { writeReason } from "@/app/actions";
import { buttonClass, Card, ErrorNote, PageTitle } from "@/components/ui";
import { listDecisions } from "@/lib/api";
import { writesEnabled } from "@/lib/auth";
import type { Decision } from "@/lib/api";
import { commentPrefix, decisionHref, githubLine, kindLabel, sentence, shortSha } from "@/lib/format";

function Missing({
  d,
  repo,
  back,
  canWrite,
}: {
  d: Decision;
  repo: string;
  back: string;
  canWrite: boolean;
}) {
  return (
    <Card className="mb-3">
      <div data-testid="missing-reason" className="flex items-start gap-4">
        <div className="min-w-0 flex-1">
          <div className="flex items-center gap-2.5">
            <span className="text-[14px] whitespace-nowrap text-muted">
              {sentence(kindLabel(d.kind))}
              {d.symbol ? ` in ${d.symbol}()` : ""}
            </span>
          </div>
          <div className="mt-1 text-[14px] text-muted">
            <span className="font-mono text-ink">
              {d.path}:{d.line}
            </span>
            {d.origin && <> · written by {d.origin}</>}
            {d.commit && <> in commit {shortSha(d.commit)}</>}
          </div>
          {/* what the fix looks like: a comment on the line above, which the scan reads first */}
          <pre className="mt-3 overflow-x-auto rounded-md border border-line bg-soft px-3.5 py-2.5 font-mono text-[13.5px] leading-relaxed">
            <span className="text-muted italic">
              {commentPrefix(d.path)} why this line is here
            </span>
            {"\n"}
            {d.snippet}
          </pre>
          {canWrite && (
            <form action={writeReason} className="mt-3 flex items-start gap-2.5">
              <input type="hidden" name="id" value={d.id} />
              <input type="hidden" name="back" value={back} />
              <input
                name="reason"
                required
                minLength={3}
                maxLength={2000}
                aria-label={`Reason for ${d.snippet}`}
                placeholder="Or write the reason here if you know it"
                className="min-w-0 flex-1 rounded-md border border-line bg-card px-3 py-1.5"
              />
              <button className={buttonClass("primary")}>Save</button>
            </form>
          )}
        </div>
        <div className="flex flex-none flex-col items-end gap-1.5 text-[14px]">
          <a href={githubLine(repo, d.path, d.line)}>View on GitHub</a>
          <Link href={decisionHref(repo, d.id)}>Open the decision</Link>
        </div>
      </div>
    </Card>
  );
}

export default async function MissingReasons({
  params,
  searchParams,
}: {
  params: Promise<{ owner: string; name: string }>;
  searchParams: Promise<{ error?: string }>;
}) {
  const { owner, name } = await params;
  const { error } = await searchParams;
  const repo = `${owner}/${name}`;
  await assertView(repo);
  const canWrite = writesEnabled();
  const all = await listDecisions(repo);
  const live = all.filter((d) => d.status !== "retired" && d.status !== "superseded");
  const missing = live
    .filter((d) => !d.reason)
    .sort((a, b) => a.path.localeCompare(b.path) || a.line - b.line);
  const byAuthor = new Map<string, number>();
  for (const d of missing) {
    const who = d.origin ?? "Unknown author";
    byAuthor.set(who, (byAuthor.get(who) ?? 0) + 1);
  }

  return (
    <>
      <PageTitle
        lead={
          <>
            These lines look deliberate, but we couldn&apos;t find out why they were written. The
            scan reads a comment on the line or the line above it, then the commit message that
            added it. {canWrite ? "If you know why, write it here. Otherwise ask" : "Ask"} whoever
            wrote the line and add a short comment above it, and the next <code>dt scan</code>{" "}
            picks it up.
          </>
        }
      >
        Missing reasons
      </PageTitle>

      <ErrorNote message={error} />
      {missing.length === 0 ? (
        <Card className="text-muted">
          Every decision in {repo} has a recorded reason.
        </Card>
      ) : (
        <div className="grid grid-cols-[1fr_260px] items-start gap-6">
          <div>
            {missing.map((d) => (
              <Missing key={d.id} d={d} repo={repo} back={`/${repo}/reasons`} canWrite={canWrite} />
            ))}
          </div>
          <Card>
            <div className="font-medium">
              {missing.length} of {live.length} without a reason
            </div>
            <div className="mt-3 text-[14px] text-muted">Who to ask</div>
            <dl className="mt-1 grid grid-cols-[1fr_auto] gap-x-3 gap-y-0.5 text-[14px]">
              {[...byAuthor].map(([who, n]) => (
                <div key={who} className="contents">
                  <dt>{who}</dt>
                  <dd className="text-right tabular-nums">{n}</dd>
                </div>
              ))}
            </dl>
            {canWrite && (
              <p className="mt-4 text-[14px] text-muted">
                Not a real decision? Open it and mark it as not a decision, and it stops being
                checked.
              </p>
            )}
          </Card>
        </div>
      )}
    </>
  );
}

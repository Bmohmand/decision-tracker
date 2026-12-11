import Link from "next/link";

import { authConfigured } from "@/auth";
import { Sidebar } from "@/components/sidebar";
import { PageTitle } from "@/components/ui";
import { visibleRepos } from "@/lib/access";
import { getFlags, getStats, listDecisions, listRepos } from "@/lib/api";
import { plural, toActOn } from "@/lib/format";
import { viewer } from "@/lib/auth";

async function RepoRow({ name, isPublic }: { name: string; isPublic: boolean }) {
  const [stats, flags, all] = await Promise.all([getStats(name), getFlags(name), listDecisions(name)]);
  const live = all.filter((d) => d.status !== "retired" && d.status !== "superseded");
  const act = toActOn(flags, live.filter((d) => d.status === "stale").length);
  const missing = live.filter((d) => !d.reason).length;
  return (
    <Link
      href={`/${name}`}
      data-testid="repo-row"
      className="grid grid-cols-[1fr_130px_170px_150px] items-center gap-4 border-t border-line px-5 py-3.5 text-ink first:border-t-0 hover:bg-raised hover:no-underline"
    >
      <span className="flex items-center gap-2.5">
        <span className="font-mono text-[14px]">{name}</span>
        {isPublic && (
          <span className="rounded border border-line2 px-1.5 text-[11.5px] text-muted">public example</span>
        )}
      </span>
      <span className="text-[13.5px] text-muted tabular-nums">{plural(live.length, "decision")}</span>
      <span className="text-[13.5px] text-muted tabular-nums">
        {missing === 0 ? "every reason known" : `${missing} missing a reason`}
      </span>
      <span className={`text-right text-[13.5px] tabular-nums ${act > 0 ? "text-stale" : "text-muted"}`}>
        {act === 0 ? "nothing to answer" : `${act} to answer`}
      </span>
      <span className="sr-only">{stats.decisions}</span>
    </Link>
  );
}

export default async function Repositories() {
  const [all, me] = await Promise.all([listRepos(), viewer()]);
  const repos = await visibleRepos(all.map((r) => r.full_name));
  const signedIn = me?.via === "github";
  return (
    <div className="flex min-h-screen">
      <Sidebar />
      <main className="min-w-0 flex-1">
        <div className="mx-auto max-w-[1120px] px-10 pt-8 pb-16">
          <PageTitle
            lead={
              signedIn
                ? "The repositories decision-tracker has seen that your GitHub account can read."
                : authConfigured()
                  ? "Public examples. Sign in with GitHub to see the repositories you work on."
                  : "Every repository decision-tracker has seen."
            }
          >
            Repositories
          </PageTitle>
          <div className="overflow-hidden rounded-xl border border-line bg-card">
            {repos.map((r) => (
              <RepoRow key={r.name} name={r.name} isPublic={r.public} />
            ))}
            {repos.length === 0 && (
              <p className="px-5 py-4 text-muted">
                Nothing to show yet. Add the Action to a repository and push to main.
              </p>
            )}
          </div>
        </div>
      </main>
    </div>
  );
}

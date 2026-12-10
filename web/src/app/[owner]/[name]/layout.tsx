import Link from "next/link";
import type { ReactNode } from "react";

import { getFlags, listDecisions } from "@/lib/api";

export default async function RepoLayout({
  children,
  params,
}: {
  children: ReactNode;
  params: Promise<{ owner: string; name: string }>;
}) {
  const { owner, name } = await params;
  const repo = `${owner}/${name}`;
  const [flags, onMain] = await Promise.all([getFlags(repo), listDecisions(repo, "stale")]);
  // decisions that need an answer: stale on main, or flagged STALE by an open PR (once each)
  const stale = new Set([
    ...onMain.map((d) => d.id),
    ...flags.filter((f) => f.kind === "stale" && f.state === "open").map((f) => f.decision.id),
  ]).size;
  return (
    <>
      <header className="bg-band text-bandink">
        <div className="mx-auto flex max-w-[1100px] items-center gap-7 px-6 py-3.5">
          <Link href="/" className="text-[15px] font-bold tracking-tight text-bandink">
            decision-tracker
          </Link>
          <nav className="flex gap-5 text-[14px]">
            <Link href={`/${repo}`} className="text-bandmuted hover:text-bandink">
              Overview
            </Link>
            <Link href={`/${repo}/inbox`} className="text-bandmuted hover:text-bandink">
              Inbox
              {stale > 0 && (
                <span
                  data-testid="inbox-count"
                  title={`${stale} stale ${stale === 1 ? "decision" : "decisions"} to answer`}
                  className="ml-1.5 rounded-full bg-stale px-1.5 text-xs font-bold text-white"
                >
                  {stale}
                </span>
              )}
            </Link>
          </nav>
          <span className="ml-auto font-mono text-[13px] text-bandmuted">{repo}</span>
        </div>
      </header>
      <main className="mx-auto max-w-[1100px] p-6">{children}</main>
    </>
  );
}

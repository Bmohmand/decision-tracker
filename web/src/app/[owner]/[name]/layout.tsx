import Link from "next/link";
import type { ReactNode } from "react";

import { Account } from "@/components/account";
import { NavLink } from "@/components/nav";
import { authConfigured } from "@/auth";
import { viewer } from "@/lib/auth";
import { getFlags, listDecisions } from "@/lib/api";
import { toActOn } from "@/lib/format";

export default async function RepoLayout({
  children,
  params,
}: {
  children: ReactNode;
  params: Promise<{ owner: string; name: string }>;
}) {
  const { owner, name } = await params;
  const repo = `${owner}/${name}`;
  const [flags, all, me] = await Promise.all([getFlags(repo), listDecisions(repo), viewer()]);
  const live = all.filter((d) => d.status !== "retired" && d.status !== "superseded");
  const staleOnMain = live.filter((d) => d.status === "stale").length;
  const noReason = live.filter((d) => !d.reason).length;
  return (
    <>
      <header className="bg-band text-bandink">
        <div className="mx-auto flex max-w-[1200px] items-center gap-8 px-8">
          <Link href="/" className="text-[16px] font-bold tracking-tight text-bandink">
            decision-tracker
          </Link>
          <nav className="flex gap-6">
            <NavLink href={`/${repo}`} label="Overview" exact />
            <NavLink
              href={`/${repo}/inbox`}
              label="Inbox"
              count={toActOn(flags, staleOnMain)}
              testId="inbox-count"
            />
            <NavLink href={`/${repo}/reasons`} label="Missing reasons" count={noReason} quiet />
          </nav>
          <a
            href={`https://github.com/${repo}`}
            className="ml-auto font-mono text-[13.5px] text-bandmuted hover:text-bandink"
          >
            {repo}
          </a>
          <Account login={me?.login ?? null} via={me?.via ?? null} canSignIn={authConfigured()} />
        </div>
      </header>
      <main className="mx-auto max-w-[1200px] px-8 pt-8 pb-16">{children}</main>
    </>
  );
}

import Link from "next/link";
import type { ReactNode } from "react";

import { getFlags } from "@/lib/api";

export default async function RepoLayout({
  children,
  params,
}: {
  children: ReactNode;
  params: Promise<{ owner: string; name: string }>;
}) {
  const { owner, name } = await params;
  const repo = `${owner}/${name}`;
  const flags = await getFlags(repo);
  const stale = flags.filter((f) => f.kind === "stale" && f.state === "open").length;
  return (
    <>
      <header className="flex items-center gap-6 border-b border-line bg-card px-6 py-3">
        <Link href="/" className="text-base font-bold text-ink">
          decision-tracker
        </Link>
        <nav className="flex gap-4">
          <Link href={`/${repo}`} className="text-muted">
            Overview
          </Link>
          <Link href={`/${repo}/inbox`} className="text-muted">
            Inbox
            {stale > 0 && (
              <span
                data-testid="inbox-count"
                title={`${stale} open STALE ${stale === 1 ? "flag" : "flags"}`}
                className="ml-1 rounded-full bg-stale px-1.5 text-xs font-bold text-white"
              >
                {stale}
              </span>
            )}
          </Link>
        </nav>
        <span className="ml-auto text-muted">{repo}</span>
      </header>
      <main className="mx-auto max-w-[1100px] p-6">{children}</main>
    </>
  );
}

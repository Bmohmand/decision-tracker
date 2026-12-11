import { notFound } from "next/navigation";
import type { ReactNode } from "react";

import { Sidebar } from "@/components/sidebar";
import { canView } from "@/lib/access";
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
  // a repo you can't see is "not found", not "forbidden", so its name doesn't leak either
  if (!(await canView(repo))) notFound();
  const [flags, all] = await Promise.all([getFlags(repo), listDecisions(repo)]);
  const live = all.filter((d) => d.status !== "retired" && d.status !== "superseded");
  const staleOnMain = live.filter((d) => d.status === "stale").length;
  const noReason = live.filter((d) => !d.reason).length;
  return (
    <div className="flex min-h-screen">
      <Sidebar repo={repo} counts={{ toAnswer: toActOn(flags, staleOnMain), noReason }} />
      <main className="min-w-0 flex-1">
        <div className="mx-auto max-w-[1120px] px-10 pt-8 pb-16">{children}</div>
      </main>
    </div>
  );
}

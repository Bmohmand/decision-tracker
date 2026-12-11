import Link from "next/link";

import { authConfigured } from "@/auth";
import { Account } from "@/components/account";
import { SideLink } from "@/components/side-link";
import { visibleRepos } from "@/lib/access";
import { listRepos } from "@/lib/api";
import { viewer } from "@/lib/auth";

export function Mark({ className = "" }: { className?: string }) {
  // the product's mark: a line of code with its reason struck through
  return (
    <svg viewBox="0 0 20 20" aria-hidden className={className}>
      <rect x="2" y="4" width="9" height="2.4" rx="1.2" fill="currentColor" />
      <rect x="2" y="9" width="16" height="2.4" rx="1.2" fill="currentColor" opacity="0.45" />
      <rect x="1" y="9.6" width="18" height="1.2" rx="0.6" fill="#f0565a" />
      <rect x="2" y="14" width="12" height="2.4" rx="1.2" fill="currentColor" opacity="0.45" />
    </svg>
  );
}

/** The app's left column: product, repos you can see, the current repo's pages, you. */
export async function Sidebar({ repo, counts }: {
  repo?: string;
  counts?: { toAnswer: number; noReason: number };
}) {
  const [all, me] = await Promise.all([listRepos(), viewer()]);
  const repos = await visibleRepos(all.map((r) => r.full_name));
  return (
    <aside className="sticky top-0 flex h-screen w-[248px] flex-none flex-col border-r border-line bg-band px-3 py-4">
      <Link href="/" className="mb-5 flex items-center gap-2 px-2.5 text-[15px] font-semibold text-ink hover:no-underline">
        <Mark className="size-5 text-ink" />
        decision-tracker
      </Link>

      {repo && counts && (
        <nav aria-label="This repository" className="mb-6 grid gap-0.5">
          <div className="mb-1 truncate px-2.5 font-mono text-[12.5px] text-faint">{repo}</div>
          <SideLink href={`/${repo}`} exact>
            Overview
          </SideLink>
          <SideLink href={`/${repo}/inbox`} count={counts.toAnswer} alert testId="inbox-count">
            Inbox
          </SideLink>
          <SideLink href={`/${repo}/reasons`} count={counts.noReason}>
            Missing reasons
          </SideLink>
          <SideLink href={`/${repo}/rules`}>Team rules (preview)</SideLink>
        </nav>
      )}

      <nav aria-label="Repositories" className="grid gap-0.5">
        <div className="mb-1 flex items-center px-2.5 text-[12.5px] text-faint">
          Repositories
          <Link href="/app" className="ml-auto text-faint hover:text-ink">
            All
          </Link>
        </div>
        {repos.map((r) => (
          <SideLink key={r.name} href={`/${r.name}`}>
            <span className="font-mono text-[13px]">{r.name.split("/")[1]}</span>
            {r.public && <span className="ml-1.5 text-[11.5px] text-faint">public</span>}
          </SideLink>
        ))}
        {repos.length === 0 && (
          <p className="px-2.5 text-[13px] text-faint">Sign in to see your repositories.</p>
        )}
      </nav>

      <div className="mt-auto border-t border-line px-2.5 pt-4">
        <Account login={me?.login ?? null} via={me?.via ?? null} canSignIn={authConfigured()} />
      </div>
    </aside>
  );
}

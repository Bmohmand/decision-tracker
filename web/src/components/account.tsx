"use client";

import { usePathname } from "next/navigation";

import { signInWithGitHub, signOutOfGitHub } from "@/app/actions";

/** Who you are, at the foot of the sidebar or in the product page's header. */
export function Account({ login, via, canSignIn, compact = false }: {
  login: string | null;
  via: "github" | "shared" | null;
  canSignIn: boolean;
  /** one line for the product page's header; the sidebar shows it as a block */
  compact?: boolean;
}) {
  const back = usePathname();
  if (login && via === "github") {
    return (
      <form action={signOutOfGitHub} className="flex items-center gap-2.5 text-[13.5px]">
        <input type="hidden" name="back" value={back} />
        <span className="grid size-6 place-items-center rounded-full bg-[#2a2d33] text-[11px] font-semibold text-ink uppercase">
          {login.slice(0, 2)}
        </span>
        <span className="min-w-0 flex-1 truncate text-ink">{login}</span>
        <button className="cursor-pointer text-muted hover:text-ink">Sign out</button>
      </form>
    );
  }
  if (login) {
    // the dev-only shared login: say so, so nobody mistakes it for a real sign-in
    return <span className="text-[13px] text-muted">acting as {login} (dev)</span>;
  }
  if (!canSignIn) {
    return compact ? null : (
      <span className="text-[13px] text-faint">Read-only. Answer flags in PR comments.</span>
    );
  }
  return (
    <form action={signInWithGitHub}>
      <input type="hidden" name="back" value={back} />
      <button
        className={`cursor-pointer rounded-md border border-line2 bg-raised text-[13.5px] font-medium text-ink hover:bg-[#1c1e22] ${
          compact ? "px-3 py-1.5" : "w-full px-3 py-1.5"
        }`}
      >
        Sign in with GitHub
      </button>
    </form>
  );
}

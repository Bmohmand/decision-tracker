"use client";

import { usePathname } from "next/navigation";

/** Sign in / sign out in the header, coming back to the page you were on. */
export function Account({ login, via, canSignIn }: {
  login: string | null;
  via: "github" | "shared" | null;
  canSignIn: boolean;
}) {
  const back = usePathname();
  if (login && via === "github") {
    return (
      <form action="/auth/logout" method="post" className="flex items-center gap-3 text-[14px]">
        <input type="hidden" name="back" value={back} />
        <span className="text-bandink">{login}</span>
        <button className="cursor-pointer text-bandmuted hover:text-bandink">Sign out</button>
      </form>
    );
  }
  if (login) {
    // the dev-only shared login: say so, so nobody mistakes it for a real sign-in
    return <span className="text-[14px] text-bandmuted">acting as {login} (dev)</span>;
  }
  if (!canSignIn) return <span className="text-[14px] text-bandmuted">read-only</span>;
  return (
    <a
      href={`/auth/login?back=${encodeURIComponent(back)}`}
      className="rounded-md border border-[#3b4d45] px-3 py-1 text-[14px] text-bandink hover:bg-[#22342c]"
    >
      Sign in with GitHub
    </a>
  );
}

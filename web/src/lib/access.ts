// Who may see which repository (server side only).
//
// A repo listed in DT_PUBLIC_REPOS (comma-separated owner/name) is open to everyone, read-only:
// that is the live example on the product page. Every other repo needs GitHub sign-in, and
// GitHub must say the signed-in person can read it, so a private repo stays private. Without
// sign-in set up (local development), everything is visible outside a production build.
import { notFound } from "next/navigation";
import { cache } from "react";

import { authConfigured } from "@/auth";
import { githubToken } from "@/lib/auth";

export function publicRepos(): string[] {
  return (process.env.DT_PUBLIC_REPOS ?? "")
    .split(",")
    .map((r) => r.trim())
    .filter((r) => /^[\w.-]+\/[\w.-]+$/.test(r));
}

/** The repo the product page links to as its live example. */
export const exampleRepo = (): string | null => publicRepos()[0] ?? null;

const devOpen = () => !authConfigured() && process.env.NODE_ENV !== "production";

async function githubCanRead(repo: string, token: string): Promise<boolean> {
  const res = await fetch(`https://api.github.com/repos/${repo}`, {
    cache: "no-store",
    headers: { Authorization: `Bearer ${token}`, Accept: "application/vnd.github+json" },
  });
  return res.ok;
}

/** Can the person behind this request see `repo`? */
export async function canView(repo: string): Promise<boolean> {
  if (publicRepos().includes(repo) || devOpen()) return true;
  if (!authConfigured() || !/^[\w.-]+\/[\w.-]+$/.test(repo)) return false;
  const me = await githubToken();
  return me ? githubCanRead(repo, me.token) : false;
}

/** The repos from `all` this person can see, public ones first. */
export async function visibleRepos(all: string[]): Promise<{ name: string; public: boolean }[]> {
  const pub = publicRepos();
  const open = devOpen();
  const me = !open && authConfigured() ? await githubToken() : null;
  const checked = await Promise.all(
    all.map(async (name) => {
      const isPublic = pub.includes(name);
      const ok = isPublic || open || (me ? await githubCanRead(name, me.token) : false);
      return ok ? { name, public: isPublic } : null;
    }),
  );
  return checked
    .filter((r) => r !== null)
    .sort((a, b) => Number(b.public) - Number(a.public) || a.name.localeCompare(b.name));
}

/** Stop here with a 404 unless this person can see `repo`. Every page under a repo calls it
 *  first, before it fetches anything: the layout's check alone isn't enough, because in this
 *  Next.js a layout and its page render in parallel and the page's data would still be sent
 *  in the 404 response (found in review of #133). Cached per request, so the GitHub check runs
 *  once however many places call it. */
export const assertView = cache(async (repo: string): Promise<void> => {
  if (!(await canView(repo))) notFound();
});

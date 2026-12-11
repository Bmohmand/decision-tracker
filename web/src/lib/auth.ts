// Who is making a change, and may they? Server side only (#127).
import { getToken } from "next-auth/jwt";
import { headers } from "next/headers";

import { auth, authConfigured } from "@/auth";

export type Viewer = { login: string; via: "github" | "shared" } | null;

/** The dev-only mode: every visitor acts as DT_DASHBOARD_LOGIN. Never when GitHub sign-in is
 *  set up, and never in production unless DT_DASHBOARD_ALLOW_SHARED_LOGIN=1 says the dashboard
 *  sits behind access control. */
function sharedLogin(): string | null {
  if (authConfigured()) return null;
  const login = process.env.DT_DASHBOARD_LOGIN;
  const allowed =
    process.env.NODE_ENV !== "production" || process.env.DT_DASHBOARD_ALLOW_SHARED_LOGIN === "1";
  return login && allowed ? login : null;
}

/** Whether this dashboard takes changes at all: GitHub sign-in is set up, or the dev-only shared
 *  login is. When it doesn't, pages show no write controls (they could only answer "read-only")
 *  and point to the PR comment commands instead. */
export function writesEnabled(): boolean {
  return authConfigured() || sharedLogin() !== null;
}

export async function viewer(): Promise<Viewer> {
  if (authConfigured()) {
    const session = await auth();
    const login = (session as { login?: string } | null)?.login;
    return login ? { login, via: "github" } : null;
  }
  const shared = sharedLogin();
  return shared ? { login: shared, via: "shared" } : null;
}

/** The signed-in person's GitHub token, read from the encrypted session cookie. */
export async function githubToken(): Promise<{ login: string; token: string } | null> {
  const req = { headers: await headers() };
  for (const secureCookie of [true, false]) {
    const jwt = await getToken({ req, secret: process.env.AUTH_SECRET, secureCookie });
    if (jwt && typeof jwt.login === "string" && typeof jwt.accessToken === "string") {
      return { login: jwt.login, token: jwt.accessToken };
    }
  }
  return null;
}

/** May the person behind this request change things in `repo`? With sign-in, GitHub decides:
 *  they need push access. Returns the login to record, or the reason they can't. */
export async function writer(repo: string): Promise<{ login: string } | { error: string }> {
  if (authConfigured()) {
    const me = await githubToken();
    if (!me) return { error: "Sign in with GitHub to make changes." };
    if (!/^[\w.-]+\/[\w.-]+$/.test(repo)) return { error: "Unknown repository." };
    const res = await fetch(`https://api.github.com/repos/${repo}`, {
      cache: "no-store",
      headers: { Authorization: `Bearer ${me.token}`, Accept: "application/vnd.github+json" },
    });
    if (res.status === 401) return { error: "Your GitHub sign-in expired. Sign in again." };
    const body = res.ok ? ((await res.json()) as { permissions?: { push?: boolean } }) : null;
    if (!body?.permissions?.push) {
      return { error: `Only people who can push to ${repo} can change its decisions.` };
    }
    return { login: me.login };
  }
  const shared = sharedLogin();
  return shared ? { login: shared } : { error: "This dashboard is read-only." };
}

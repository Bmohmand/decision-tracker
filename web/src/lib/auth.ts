// Who is making a change, and may they? Server side only (#127).
import { cookies } from "next/headers";

import { readSession, SESSION_COOKIE, signInConfigured } from "./session";

export type Viewer = { login: string; via: "github" | "shared" } | null;

/** The signed-in person, or the dev-only shared login, or nobody. */
export async function viewer(): Promise<Viewer> {
  const s = readSession((await cookies()).get(SESSION_COOKIE)?.value);
  if (s) return { login: s.login, via: "github" };
  const shared = sharedLogin();
  return shared ? { login: shared, via: "shared" } : null;
}

/** The old mode: every visitor acts as DT_DASHBOARD_LOGIN. Only outside production, or when
 *  DT_DASHBOARD_ALLOW_SHARED_LOGIN=1 says the dashboard sits behind access control. */
function sharedLogin(): string | null {
  const login = process.env.DT_DASHBOARD_LOGIN;
  const allowed =
    process.env.NODE_ENV !== "production" || process.env.DT_DASHBOARD_ALLOW_SHARED_LOGIN === "1";
  return login && allowed ? login : null;
}

/** May the person behind this request change things in `repo`? With sign-in, GitHub decides:
 *  they need push access. Returns the login to record, or the reason they can't. */
export async function writer(repo: string): Promise<{ login: string } | { error: string }> {
  const s = readSession((await cookies()).get(SESSION_COOKIE)?.value);
  if (s) {
    if (!/^[\w.-]+\/[\w.-]+$/.test(repo)) return { error: "Unknown repository." };
    const res = await fetch(`https://api.github.com/repos/${repo}`, {
      cache: "no-store",
      headers: { Authorization: `Bearer ${s.token}`, Accept: "application/vnd.github+json" },
    });
    if (res.status === 401) return { error: "Your GitHub sign-in expired. Sign in again." };
    const body = res.ok ? ((await res.json()) as { permissions?: { push?: boolean } }) : null;
    if (!body?.permissions?.push) {
      return { error: `Only people who can push to ${repo} can change its decisions.` };
    }
    return { login: s.login };
  }
  const shared = sharedLogin();
  if (shared) return { login: shared };
  return {
    error: signInConfigured()
      ? "Sign in with GitHub to make changes."
      : "This dashboard is read-only.",
  };
}

export { signInConfigured };

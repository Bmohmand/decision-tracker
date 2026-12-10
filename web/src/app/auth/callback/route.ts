import { cookies } from "next/headers";
import { NextResponse, type NextRequest } from "next/server";

import {
  readSession,
  sameState,
  seal,
  SESSION_COOKIE,
  SESSION_SECONDS,
  signInConfigured,
  STATE_COOKIE,
  unseal,
} from "@/lib/session";

function fail(request: NextRequest, back: string, message: string) {
  const to = new URL(back, request.nextUrl.origin);
  to.searchParams.set("error", message);
  return NextResponse.redirect(to);
}

/** GitHub sends the person back here with `code` and `state`. */
export async function GET(request: NextRequest) {
  const jar = await cookies();
  const pending = unseal<{ state: string; back: string }>(jar.get(STATE_COOKIE)?.value);
  jar.delete({ name: STATE_COOKIE, path: "/auth" });
  const back = pending?.back ?? "/";
  if (!signInConfigured()) return fail(request, back, "Sign-in isn't set up on this dashboard.");

  const params = request.nextUrl.searchParams;
  if (!pending || !sameState(pending.state, params.get("state") ?? undefined)) {
    return fail(request, back, "Sign-in expired or was started somewhere else. Try again.");
  }
  const code = params.get("code");
  if (!code) return fail(request, back, "GitHub didn't sign you in.");

  const tokenRes = await fetch("https://github.com/login/oauth/access_token", {
    method: "POST",
    cache: "no-store",
    headers: { Accept: "application/json", "Content-Type": "application/json" },
    body: JSON.stringify({
      client_id: process.env.GITHUB_CLIENT_ID,
      client_secret: process.env.GITHUB_CLIENT_SECRET,
      code,
      redirect_uri: `${request.nextUrl.origin}/auth/callback`,
    }),
  });
  const token = tokenRes.ok
    ? ((await tokenRes.json()) as { access_token?: string }).access_token
    : undefined;
  if (!token) return fail(request, back, "GitHub didn't sign you in.");

  const userRes = await fetch("https://api.github.com/user", {
    cache: "no-store",
    headers: { Authorization: `Bearer ${token}`, Accept: "application/vnd.github+json" },
  });
  const login = userRes.ok ? ((await userRes.json()) as { login?: string }).login : undefined;
  if (!login) return fail(request, back, "Couldn't read your GitHub account.");

  const session = { login, token, exp: Date.now() + SESSION_SECONDS * 1000 };
  // a sealed cookie we can't open again means the secret is wrong: fail now, not on every page
  const sealed = seal(session);
  if (!readSession(sealed)) return fail(request, back, "Sign-in isn't set up correctly.");
  jar.set(SESSION_COOKIE, sealed, {
    httpOnly: true,
    secure: process.env.NODE_ENV === "production",
    sameSite: "lax",
    path: "/",
    maxAge: SESSION_SECONDS,
  });
  return NextResponse.redirect(new URL(back, request.nextUrl.origin));
}

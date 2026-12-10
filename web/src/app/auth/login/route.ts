import { cookies } from "next/headers";
import { NextResponse, type NextRequest } from "next/server";

import { newState, safeBack, seal, signInConfigured, STATE_COOKIE } from "@/lib/session";

/** Start the GitHub OAuth web flow. `?back=/owner/name/...` is where to land afterwards. */
export async function GET(request: NextRequest) {
  const back = safeBack(request.nextUrl.searchParams.get("back"));
  if (!signInConfigured()) {
    const to = new URL(back, request.nextUrl.origin);
    to.searchParams.set("error", "Sign-in isn't set up on this dashboard.");
    return NextResponse.redirect(to);
  }
  const state = newState();
  const jar = await cookies();
  // the state and where to go back to, sealed so neither can be swapped on the way
  jar.set(STATE_COOKIE, seal({ state, back }), {
    httpOnly: true,
    secure: process.env.NODE_ENV === "production",
    sameSite: "lax",
    path: "/auth",
    maxAge: 10 * 60,
  });
  const url = new URL("https://github.com/login/oauth/authorize");
  url.searchParams.set("client_id", process.env.GITHUB_CLIENT_ID!);
  url.searchParams.set("redirect_uri", `${request.nextUrl.origin}/auth/callback`);
  // the login is all we need; push access to public repos is visible with any token
  url.searchParams.set("scope", "read:user");
  url.searchParams.set("state", state);
  url.searchParams.set("allow_signup", "false");
  return NextResponse.redirect(url);
}

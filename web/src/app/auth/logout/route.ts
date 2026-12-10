import { cookies } from "next/headers";
import { NextResponse, type NextRequest } from "next/server";

import { safeBack, SESSION_COOKIE } from "@/lib/session";

/** POST only, so a link or an image on another site can't sign someone out. */
export async function POST(request: NextRequest) {
  const form = await request.formData();
  (await cookies()).delete(SESSION_COOKIE);
  return NextResponse.redirect(new URL(safeBack(form.get("back")), request.nextUrl.origin), 303);
}

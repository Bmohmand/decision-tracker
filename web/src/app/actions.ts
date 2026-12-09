"use server";

// Writes go through the server so the API token never reaches the browser.
//
// Who is acting: the API takes the login as text (a known gap, see PR #55), so the dashboard
// does not ask the visitor for one. It acts as DT_DASHBOARD_LOGIN, and with that unset the
// dashboard is read-only. A production build also refuses writes unless
// DT_DASHBOARD_ALLOW_SHARED_LOGIN=1, because every visitor would act as that one login: only set
// it behind access control (hard rule 2 wants the real person's login; that needs OAuth).
import { revalidatePath } from "next/cache";
import { redirect } from "next/navigation";

import { ApiError, post } from "@/lib/api";

const str = (form: FormData, key: string) => {
  const v = form.get(key);
  return typeof v === "string" ? v : "";
};

async function write(form: FormData, path: string, body: Record<string, unknown>) {
  // only ever send the visitor back to a page of this site: "/x", not "//host" or "/\host"
  const raw = str(form, "back");
  const back = /^\/(?![/\\])/.test(raw) ? raw.split("?")[0] : "/";
  const login = process.env.DT_DASHBOARD_LOGIN;
  const shared =
    process.env.NODE_ENV !== "production" || process.env.DT_DASHBOARD_ALLOW_SHARED_LOGIN === "1";
  let error: string | null = null;
  if (!login) {
    error = "This dashboard is read-only (DT_DASHBOARD_LOGIN is not set).";
  } else if (!shared) {
    error =
      "Writes are off: every visitor would act as one shared login. Set " +
      "DT_DASHBOARD_ALLOW_SHARED_LOGIN=1 only behind access control.";
  } else {
    try {
      await post(path, { login, ...body });
    } catch (e) {
      if (!(e instanceof ApiError)) throw e;
      error = e.message;
    }
  }
  if (error) redirect(`${back}?error=${encodeURIComponent(error)}`);
  revalidatePath("/", "layout");
  redirect(back);
}

export async function resolveDecision(form: FormData) {
  const action = str(form, "action");
  // "still valid" on a STALE that only an open PR raised answers that PR's flag (decision 0008)
  const pr = Number(str(form, "pr"));
  await write(form, `/decisions/${encodeURIComponent(str(form, "id"))}/resolve`, {
    action,
    ...(action === "supersede" ? { superseded_by: str(form, "superseded_by") } : {}),
    ...(action === "still_valid" && Number.isInteger(pr) && pr > 0 ? { pr } : {}),
  });
}

export async function approveDecision(form: FormData) {
  // false marks it "not a decision": the API retires it (store._STATUS)
  await write(form, `/decisions/${encodeURIComponent(str(form, "id"))}/approve`, {
    approve: str(form, "approve") === "true",
  });
}

export async function reviewAssumption(form: FormData) {
  await write(form, `/assumptions/${Number(str(form, "id"))}/approve`, {
    approve: str(form, "approve") === "true",
  });
}

export async function dismissFlag(form: FormData) {
  await write(form, `/flags/${Number(str(form, "id"))}/dismiss`, {});
}

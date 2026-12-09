"use server";

// Writes go through the server so the API token never reaches the browser.
//
// Who is acting: the API takes the login as text (a known gap, see PR #55), so the dashboard
// does not ask the visitor for one. It acts as DT_DASHBOARD_LOGIN, and with that unset the
// dashboard is read-only. Do not set it on a deployment that strangers can open.
import { revalidatePath } from "next/cache";
import { redirect } from "next/navigation";

import { ApiError, post } from "@/lib/api";

const str = (form: FormData, key: string) => {
  const v = form.get(key);
  return typeof v === "string" ? v : "";
};

async function write(form: FormData, path: string, body: Record<string, unknown>) {
  // only ever send the visitor back to a page of this site
  const back = str(form, "back").startsWith("/") ? str(form, "back").split("?")[0] : "/";
  const login = process.env.DT_DASHBOARD_LOGIN;
  let error: string | null = null;
  if (!login) {
    error = "This dashboard is read-only (DT_DASHBOARD_LOGIN is not set).";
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
  await write(form, `/decisions/${encodeURIComponent(str(form, "id"))}/resolve`, {
    action,
    ...(action === "supersede" ? { superseded_by: str(form, "superseded_by") } : {}),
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

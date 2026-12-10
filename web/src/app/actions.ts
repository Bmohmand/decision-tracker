"use server";

// Writes go through the server so the API token never reaches the browser.
//
// Who is acting (#127): the person signed in with GitHub, and only if GitHub says they can push
// to the repo. The login sent to the API comes from that session, never from the form (hard
// rule 2). Without sign-in, the dev-only shared login (DT_DASHBOARD_LOGIN) still works outside
// production; otherwise the dashboard is read-only. The API itself still takes the login as
// text from whoever holds DT_API_TOKEN (the rest of #55).
import { revalidatePath } from "next/cache";
import { redirect } from "next/navigation";

import { signIn, signOut } from "@/auth";
import { writer } from "@/lib/auth";
import { ApiError, getDecision, getFlags, listDecisions, post } from "@/lib/api";
import { safeBack } from "@/lib/paths";

const str = (form: FormData, key: string) => {
  const v = form.get(key);
  return typeof v === "string" ? v : "";
};

/** The repo a write is about: the page it came from, /owner/name/... */
function repoOf(back: string): string | null {
  const [owner, name] = back.split("?")[0].split("/").filter(Boolean);
  return owner && name ? `${owner}/${name}` : null;
}

type Target =
  | { decision: string }
  | { flag: number }
  | { assumption: number; decision: string };

/** The thing being changed must belong to the repo the person was checked against, or a form
 *  posted from one repo's page could change another repo's data. */
async function belongs(repo: string, t: Target): Promise<boolean> {
  if ("flag" in t) return (await getFlags(repo)).some((f) => f.id === t.flag);
  const ids = new Set((await listDecisions(repo)).map((d) => d.id));
  if (!ids.has(t.decision)) return false;
  if ("assumption" in t) {
    const d = await getDecision(t.decision);
    return Boolean(d?.assumptions.some((a) => a.id === t.assumption));
  }
  return true;
}

async function write(
  form: FormData,
  target: Target,
  path: string,
  body: Record<string, unknown>,
  also: string[] = [],
) {
  const back = safeBack(str(form, "back")).split("?")[0];
  const repo = repoOf(back);
  let error: string | null = null;
  if (!repo) {
    error = "Unknown repository.";
  } else {
    const who = await writer(repo);
    if ("error" in who) {
      error = who.error;
    } else if (!(await belongs(repo, target))) {
      error = "That isn't part of this repository.";
    } else if (also.length > 0) {
      const ids = new Set((await listDecisions(repo)).map((d) => d.id));
      if (also.some((id) => !ids.has(id))) error = "That isn't part of this repository.";
    }
    if (!error && !("error" in who)) {
      try {
        await post(path, { ...body, login: who.login });
      } catch (e) {
        if (!(e instanceof ApiError)) throw e;
        error = e.message;
      }
    }
  }
  if (error) redirect(`${back}?error=${encodeURIComponent(error)}`);
  revalidatePath("/", "layout");
  redirect(back);
}

const decisionPath = (id: string, action: string) => `/decisions/${encodeURIComponent(id)}/${action}`;

export async function resolveDecision(form: FormData) {
  const id = str(form, "id");
  const action = str(form, "action");
  // "still valid" on a STALE that only an open PR raised answers that PR's flag (decision 0008)
  const pr = Number(str(form, "pr"));
  const by = str(form, "superseded_by");
  await write(
    form,
    { decision: id },
    decisionPath(id, "resolve"),
    {
      action,
      ...(action === "supersede" ? { superseded_by: by } : {}),
      ...(action === "still_valid" && Number.isInteger(pr) && pr > 0 ? { pr } : {}),
    },
    action === "supersede" ? [by] : [],
  );
}

export async function approveDecision(form: FormData) {
  const id = str(form, "id");
  // false marks it "not a decision": the API retires it (store._STATUS)
  await write(form, { decision: id }, decisionPath(id, "approve"), {
    approve: str(form, "approve") === "true",
  });
}

export async function reviewAssumption(form: FormData) {
  const id = Number(str(form, "id"));
  await write(form, { assumption: id, decision: str(form, "decision") }, `/assumptions/${id}/approve`, {
    approve: str(form, "approve") === "true",
  });
}

export async function dismissFlag(form: FormData) {
  const id = Number(str(form, "id"));
  await write(form, { flag: id }, `/flags/${id}/dismiss`, {});
}

export async function writeReason(form: FormData) {
  const id = str(form, "id");
  await write(form, { decision: id }, decisionPath(id, "reason"), {
    reason: str(form, "reason").trim(),
  });
}

export async function addAssumption(form: FormData) {
  const id = str(form, "id");
  const check = str(form, "check").trim();
  await write(form, { decision: id }, decisionPath(id, "assumptions"), {
    statement: str(form, "statement").trim(),
    ...(check ? { check } : {}),
  });
}

// Sign-in and sign-out go through Auth.js. As server actions they get Next's same-origin check,
// so another site can't post them.
export async function signInWithGitHub(form: FormData) {
  await signIn("github", { redirectTo: safeBack(str(form, "back")) });
}

export async function signOutOfGitHub(form: FormData) {
  await signOut({ redirectTo: safeBack(str(form, "back")) });
}

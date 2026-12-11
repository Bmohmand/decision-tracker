// Typed reads from the decision-tracker API. The types come from docs/api/openapi.json
// (`npm run gen:api`), so a contract change shows up here as a type error.
import { cache } from "react";

import type { components } from "./schema";

type S = components["schemas"];
export type Assumption = S["Assumption"];
export type Decision = S["Decision"];
export type DecisionDetail = S["DecisionDetail"];
export type DecisionSummary = S["DecisionSummary"];
export type EventRecord = S["EventRecord"];
export type FlagRecord = S["FlagRecord"];
export type RepoStats = S["RepoStats"];
export type RepoSummary = S["RepoSummary"];
export type TreeNode = S["TreeNode"];
export type ResolveAction = S["ResolveRequest"]["action"];
export type Rule = S["Rule"];

export const API_URL = (process.env.NEXT_PUBLIC_API_URL ?? "http://127.0.0.1:8000").replace(
  /\/$/,
  "",
);

export class ApiError extends Error {
  constructor(
    public status: number,
    message: string,
  ) {
    super(message);
  }
}

async function get<T>(path: string): Promise<T> {
  const res = await fetch(API_URL + path, { cache: "no-store" });
  if (!res.ok) throw new ApiError(res.status, `GET ${path} returned ${res.status}`);
  return (await res.json()) as T;
}

/** Write routes need the token when the API has DT_API_TOKEN set. Server side only. */
export async function post<T>(path: string, body: unknown): Promise<T> {
  const token = process.env.DT_API_TOKEN;
  const res = await fetch(API_URL + path, {
    method: "POST",
    cache: "no-store",
    headers: {
      "Content-Type": "application/json",
      ...(token ? { Authorization: `Bearer ${token}` } : {}),
    },
    body: JSON.stringify(body),
  });
  if (!res.ok) {
    const detail = await res.json().then(
      (j) => (typeof j?.detail === "string" ? j.detail : JSON.stringify(j)),
      () => "",
    );
    throw new ApiError(res.status, detail || `POST ${path} returned ${res.status}`);
  }
  return (await res.json()) as T;
}

const q = encodeURIComponent;

export const listRepos = () => get<RepoSummary[]>("/repos");
export const getStats = (repo: string) => get<RepoStats>(`/repos/${repo}/stats`);
export const getTree = (repo: string) => get<TreeNode>(`/repos/${repo}/tree`);
export const listDecisions = (repo: string, status?: Decision["status"]) =>
  get<Decision[]>(`/decisions?repo=${q(repo)}${status ? `&status=${status}` : ""}`);
// cached per request: the layout and the page both need the repo's flags
export const getFlags = cache((repo: string) => get<FlagRecord[]>(`/flags?repo=${q(repo)}`));

export async function getDecision(id: string): Promise<DecisionDetail | null> {
  try {
    return await get<DecisionDetail>(`/decisions/${q(id)}`);
  } catch (e) {
    if (e instanceof ApiError && e.status === 404) return null;
    throw e;
  }
}

/** Team rules (demo branch). null when the API predates them (404). */
export async function getRules(repo: string): Promise<Rule[] | null> {
  try {
    return await get<Rule[]>(`/repos/${repo}/rules`);
  } catch (e) {
    if (e instanceof ApiError && e.status === 404) return null;
    throw e;
  }
}

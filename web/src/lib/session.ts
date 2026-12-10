// Sign-in session for the dashboard (#127). Server side only.
//
// The cookie holds the GitHub login and the user's OAuth token, sealed with AES-256-GCM under a
// key derived from DT_SESSION_SECRET: GCM authenticates as well as encrypts, so a cookie that
// was changed or made up does not open. The token never reaches the browser in the clear; the
// dashboard uses it to ask GitHub whether this person can push to a repo before a write.
import { createCipheriv, createDecipheriv, createHash, randomBytes, timingSafeEqual } from "node:crypto";

export const SESSION_COOKIE = "dt_session";
export const STATE_COOKIE = "dt_oauth_state";
export const SESSION_SECONDS = 8 * 60 * 60;

export type Session = { login: string; token: string; exp: number };

function key(): Buffer | null {
  const secret = process.env.DT_SESSION_SECRET;
  // a short secret is a guessable one; refuse rather than sign with it
  if (!secret || secret.length < 32) return null;
  return createHash("sha256").update(`dt-session:${secret}`).digest();
}

/** Sign-in needs a GitHub OAuth app and a session secret. Without them the dashboard is
 *  read-only (or uses the dev-only shared login, see actions.ts). */
export const signInConfigured = () =>
  Boolean(process.env.GITHUB_CLIENT_ID && process.env.GITHUB_CLIENT_SECRET && key());

export function seal(value: object): string {
  const k = key();
  if (!k) throw new Error("DT_SESSION_SECRET is not set (32+ characters)");
  const iv = randomBytes(12);
  const cipher = createCipheriv("aes-256-gcm", k, iv);
  const body = Buffer.concat([cipher.update(JSON.stringify(value), "utf8"), cipher.final()]);
  return [iv, cipher.getAuthTag(), body].map((b) => b.toString("base64url")).join(".");
}

export function unseal<T>(sealed: string | undefined): T | null {
  const k = key();
  if (!k || !sealed) return null;
  const parts = sealed.split(".");
  if (parts.length !== 3) return null;
  try {
    const [iv, tag, body] = parts.map((p) => Buffer.from(p, "base64url"));
    if (iv.length !== 12 || tag.length !== 16) return null;
    const decipher = createDecipheriv("aes-256-gcm", k, iv);
    decipher.setAuthTag(tag);
    const text = Buffer.concat([decipher.update(body), decipher.final()]).toString("utf8");
    return JSON.parse(text) as T;
  } catch {
    return null;
  }
}

/** A session that opens and hasn't expired, or null. */
export function readSession(cookie: string | undefined, now = Date.now()): Session | null {
  const s = unseal<Session>(cookie);
  if (!s || typeof s.login !== "string" || typeof s.token !== "string") return null;
  if (typeof s.exp !== "number" || s.exp < now) return null;
  return s;
}

export const newState = () => randomBytes(24).toString("base64url");

export function sameState(a: string | undefined, b: string | undefined): boolean {
  if (!a || !b || a.length !== b.length) return false;
  return timingSafeEqual(Buffer.from(a), Buffer.from(b));
}

/** Only ever send someone back to a page of this site: "/x", not "//host" or "/\host". */
export const safeBack = (raw: unknown) =>
  typeof raw === "string" && /^\/(?![/\\])/.test(raw) ? raw.split("#")[0] : "/";

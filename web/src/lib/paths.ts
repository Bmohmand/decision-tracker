/** Only ever send someone back to a page of this site. A path that starts with one "/" and
 *  has no backslash or control character: browsers drop tabs and newlines in a URL, so
 *  "/<tab>/evil.com" would otherwise become "//evil.com" (found in review of #128). */
export function safeBack(raw: unknown): string {
  if (typeof raw !== "string") return "/";
  if (!raw.startsWith("/") || raw.startsWith("//") || /[\\\x00-\x1f\x7f]/.test(raw)) return "/";
  return raw.split("#")[0];
}

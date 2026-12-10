import { expect, test } from "@playwright/test";

import { readSession, safeBack, seal, unseal } from "../src/lib/session";

// the sealed session cookie (#127): only this server can make or read one
test.describe("session cookie", () => {
  const secret = "a".repeat(40);
  test.beforeEach(() => {
    process.env.DT_SESSION_SECRET = secret;
  });
  test.afterAll(() => {
    delete process.env.DT_SESSION_SECRET;
  });

  test("opens what it sealed, and nothing else", () => {
    const s = { login: "Bmohmand", token: "gho_x", exp: Date.now() + 60_000 };
    const sealed = seal(s);
    expect(sealed).not.toContain("gho_x"); // the token is encrypted, not just signed
    expect(readSession(sealed)).toEqual(s);

    const [iv, tag, body] = sealed.split(".");
    const flipped = body.slice(0, -2) + (body.endsWith("AA") ? "BB" : "AA");
    expect(readSession([iv, tag, flipped].join("."))).toBeNull();
    expect(readSession("not.a.cookie")).toBeNull();
    expect(readSession(undefined)).toBeNull();

    process.env.DT_SESSION_SECRET = "b".repeat(40);
    expect(readSession(sealed)).toBeNull(); // another secret can't open it
  });

  test("an expired session is no session", () => {
    expect(readSession(seal({ login: "x", token: "t", exp: Date.now() - 1 }))).toBeNull();
  });

  test("a short secret is refused", () => {
    process.env.DT_SESSION_SECRET = "short";
    expect(() => seal({ a: 1 })).toThrow();
    expect(unseal("x.y.z")).toBeNull();
  });

  test("back links stay on this site", () => {
    expect(safeBack("/acme/payments/inbox")).toBe("/acme/payments/inbox");
    expect(safeBack("//evil.example")).toBe("/");
    expect(safeBack("/\\evil.example")).toBe("/");
    expect(safeBack("https://evil.example")).toBe("/");
    expect(safeBack(undefined)).toBe("/");
  });
});

test("without a GitHub OAuth app, sign-in says so instead of failing", async ({ page }) => {
  await page.goto("/auth/login?back=/acme/payments");
  await expect(page).toHaveURL(/\/acme\/payments\?error=/);
  await expect(page.getByTestId("error-note")).toContainText("Sign-in isn't set up");
});

import { execFileSync } from "node:child_process";

import { expect, test } from "@playwright/test";

// Runs after the write tests: PR #2 merges into the demo's main and the push sync runs, as the
// Action would on a real merge (spec 02). The urllib3 pin is then stale on main, not only
// flagged by an open PR.
test.beforeAll(() => {
  execFileSync(
    "python",
    [
      "../scripts/seed_dashboard.py",
      "--db",
      "../.dt-run/e2e.db",
      "--demo",
      "../.dt-run/e2e-repo",
      "--merge-pr",
      "2",
    ],
    { stdio: "inherit" },
  );
});

test("stale on main: the page says what broke, at which commit, and offers all three answers", async ({
  page,
}) => {
  await page.goto("/acme/payments/inbox?show=stale");
  // a decision stale on main has no flag, and the tab still counts it
  await expect(page.getByRole("link", { name: /^Stale 1$/ })).toBeVisible();
  await page
    .getByTestId("stale-on-main")
    .getByRole("link", { name: "Resolve" })
    .click();

  await expect(page.getByRole("heading", { level: 1 })).toContainText("STALE");
  const cause = page.getByTestId("stale-cause");
  await expect(cause).toContainText('It relied on "botocore is below 1.31"');
  await expect(cause).toContainText(/at commit [0-9a-f]{7}/);
  await expect(cause).toContainText("botocore declared ==1.31.0");
  await expect(
    page.getByRole("button", { name: "Retire", exact: true }),
  ).toBeVisible();
  await expect(page.getByTestId("history")).toContainText(
    "Went stale on main at commit",
  );
  await expect(page.getByTestId("history")).not.toContainText("decision.stale");
});

test("a decision the merge added can be approved from its page", async ({
  page,
}) => {
  await page.goto("/acme/payments");
  await page
    .getByTestId("decision-row")
    .filter({ hasText: "botocore==1.31.0" })
    .click();
  await expect(page.getByRole("heading", { level: 1 })).toContainText(
    "pending",
  );
  // history names the decision it replaced, not its id
  await expect(page.getByTestId("history")).toContainText(
    "Replaced botocore==1.29.0",
  );
  await expect(page.getByTestId("history")).toContainText("First seen on main");

  await page.getByRole("button", { name: "Approve decision" }).click();
  await expect(page.getByRole("heading", { level: 1 })).toContainText(
    "approved",
  );
  await expect(page.getByTestId("approve-decision")).toHaveCount(0);
  await expect(page.getByText("approved by e2e")).toBeVisible();
});

// Retires fastapi==0.115.0 for good: keep this the last test that looks at that pin
// (1-overview only reads it, before this file runs).
test("a pending decision can be marked not a decision, and it is closed", async ({
  page,
}) => {
  await page.goto("/acme/payments");
  await page
    .getByTestId("decision-row")
    .filter({ hasText: "fastapi==0.115.0" })
    .click();
  await expect(page.getByRole("heading", { level: 1 })).toContainText(
    "pending",
  );

  // it can't be undone from the dashboard, so it asks first; cancelling leaves it pending
  const asked: string[] = [];
  page.once("dialog", (d) => {
    asked.push(d.message());
    void d.dismiss();
  });
  await page.getByRole("button", { name: "Not a decision" }).click();
  await expect.poll(() => asked).toEqual([
    "Mark as not a decision? This can't be undone from the dashboard.",
  ]);
  await expect(page.getByRole("heading", { level: 1 })).toContainText(
    "pending",
  );
  await expect(page.getByTestId("approve-decision")).toHaveCount(1);

  page.once("dialog", (d) => void d.accept());
  await page.getByRole("button", { name: "Not a decision" }).click();
  await expect(page.getByRole("heading", { level: 1 })).toContainText(
    "retired",
  );
  await expect(page.getByTestId("approve-decision")).toHaveCount(0);
  await expect(page.getByTestId("history")).toContainText(
    "Marked not a decision",
  );
});

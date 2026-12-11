import { expect, test } from "@playwright/test";

test("the product page shows the PR and links to the live example", async ({ page }) => {
  await page.goto("/");
  await expect(page.getByRole("heading", { level: 1 })).toBeVisible();
  await expect(page.getByText("1 past decision(s) this PR makes stale")).toBeVisible();
  await page.getByRole("link", { name: "See the live example" }).click();
  await expect(page).toHaveURL(/\/acme\/payments$/);
});

test("the app lists the repositories you can see, and hides the rest", async ({ page }) => {
  await page.goto("/app");
  await expect(page.getByTestId("repo-row")).toHaveCount(1);
  await expect(page.getByTestId("repo-row")).toContainText("acme/payments");
  await expect(page.getByTestId("repo-row")).toContainText("public example");
  // not public and nobody signed in: a production build says it doesn't exist
  const res = await page.goto("/someone/private-repo");
  expect(res?.status()).toBe(404);
});

test("overview: the STALE flag is the first thing on the page", async ({ page }) => {
  await page.goto("/acme/payments");

  const banner = page.getByTestId("stale-banner");
  await expect(banner).toContainText("PR #2 would make 1 decision stale");
  await expect(banner).toContainText("botocore is below 1.31");
  // one STALE flag and three UNDO flags; the card and the nav count the same things
  await expect(page.getByTestId("stale-count")).toHaveText("4");
  await expect(page.getByTestId("inbox-count")).toHaveText("4");

  const rows = page.getByTestId("decision-row");
  await expect(rows).toHaveCount(8);
  // flagged by an open PR: the decision keeps its status on main next to the flag
  const pin = rows.filter({ hasText: "urllib3<2" });
  await expect(pin).toContainText("STALE in PR #2");
  await expect(pin).toContainText("approved");
  await expect(rows.filter({ hasText: "botocore==1.29.0" })).toContainText("PR #2 changes it");
  await expect(rows.filter({ hasText: "fastapi==" })).toContainText("No reason recorded");
});

test("overview filters narrow the list and keep the counts honest", async ({ page }) => {
  await page.goto("/acme/payments?show=noreason");
  const rows = page.getByTestId("decision-row");
  await expect(rows).toHaveCount(2);
  await expect(page.getByText("Showing 2 of 8")).toBeVisible();
  await page.getByRole("searchbox", { name: "Search decisions" }).fill("botocore");
  await page.getByRole("button", { name: "Search" }).click();
  // the search keeps the "No reason" chip, and nothing without a reason mentions botocore
  await expect(page.getByText("Nothing matches.")).toBeVisible();
  await page.goto("/acme/payments?q=botocore");
  await expect(rows.filter({ hasText: "urllib3<2" })).toHaveCount(1);
  // a repeated param takes the first value instead of crashing the page
  await page.goto("/acme/payments?q=urllib3&q=nothing");
  await expect(rows.filter({ hasText: "urllib3<2" })).toHaveCount(1);
});

test("missing reasons lists each line without one, with where to add it", async ({ page }) => {
  await page.goto("/acme/payments/reasons");
  const items = page.getByTestId("missing-reason");
  await expect(items).toHaveCount(2);
  await expect(items.filter({ hasText: "fastapi==0.115.0" })).toContainText("requirements.txt:1");
  await expect(items.first().getByRole("link", { name: "View on GitHub" })).toHaveAttribute(
    "href",
    /^https:\/\/github\.com\/acme\/payments\/blob\/HEAD\/requirements\.txt#L1$/,
  );
});

test("overview: a module-level decision sits on its folder, not on the file", async ({ page }) => {
  await page.goto("/acme/payments");
  const rows = page.getByTestId("decision-row");
  const pin = rows.filter({ hasText: "starlette<0.39" });
  await expect(pin).toHaveAttribute("data-node", "services/api");
  await expect(pin).toContainText("whole folder, in requirements.txt");

  const nodes = page.getByTestId("tree-node");
  await expect(nodes.and(page.locator('[data-path="services/api"]'))).toContainText("api/");
  await expect(nodes.and(page.locator('[data-path="services/api/requirements.txt"]'))).toHaveCount(0);
  // a file-level decision stays where it was, and a repo-level manifest keeps its file node
  await expect(rows.filter({ hasText: "RETRY_TIMEOUT_S" })).toHaveAttribute(
    "data-node",
    "payments/client.py",
  );
  await expect(rows.filter({ hasText: "urllib3<2" })).toHaveAttribute("data-node", "requirements.txt");
});

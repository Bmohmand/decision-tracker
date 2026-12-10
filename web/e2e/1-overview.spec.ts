import { expect, test } from "@playwright/test";

test("the landing page shows a sample comment and links to each repo", async ({ page }) => {
  await page.goto("/");
  await expect(page.getByRole("heading", { level: 1 })).toBeVisible();
  await expect(page.getByText("1 past decision this PR makes stale")).toBeVisible();
  await page.getByRole("link", { name: "Open acme/payments" }).click();
  await expect(page).toHaveURL(/\/acme\/payments$/);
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
  await expect(rows).toHaveCount(7);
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
  await expect(page.getByText("Showing 2 of 7")).toBeVisible();
  await page.getByRole("searchbox", { name: "Search decisions" }).fill("botocore");
  await page.getByRole("button", { name: "Search" }).click();
  // the search keeps the "No reason" chip, and nothing without a reason mentions botocore
  await expect(page.getByText("Nothing matches.")).toBeVisible();
  await page.goto("/acme/payments?q=botocore");
  await expect(rows.filter({ hasText: "urllib3<2" })).toHaveCount(1);
});

test("missing reasons lists each line without one, with where to add it", async ({ page }) => {
  await page.goto("/acme/payments/reasons");
  const items = page.getByTestId("missing-reason");
  await expect(items).toHaveCount(2);
  await expect(items.filter({ hasText: "fastapi==0.115.0" })).toContainText("requirements.txt:1");
  await expect(items.first().getByRole("link", { name: "View on GitHub" })).toHaveAttribute(
    "href",
    /^https:\/\/github\.com\/acme\/payments\/blob\/[0-9a-f]+\/requirements\.txt#L1$/,
  );
});

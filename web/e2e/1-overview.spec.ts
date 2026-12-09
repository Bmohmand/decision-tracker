import { expect, test } from "@playwright/test";

test("overview: the STALE flag is the first thing on the page", async ({ page }) => {
  await page.goto("/");
  await expect(page).toHaveURL(/\/acme\/payments$/);

  const banner = page.getByTestId("stale-banner");
  await expect(banner).toContainText("PR #2 would make 1 decision stale");
  await expect(banner).toContainText("botocore is below 1.31");
  await expect(page.getByTestId("stale-count")).toHaveText("1");
  await expect(page.getByTestId("inbox-count")).toHaveText("1");

  const rows = page.getByTestId("decision-row");
  await expect(rows).toHaveCount(7);
  // flagged by an open PR: the decision keeps its status on main next to the flag
  const pin = rows.filter({ hasText: "urllib3<2" });
  await expect(pin).toContainText("STALE in PR #2");
  await expect(pin).toContainText("approved");
  await expect(rows.filter({ hasText: "botocore==1.29.0" })).toContainText("PR #2 changes it");
  await expect(rows.filter({ hasText: "fastapi==" })).toContainText("no reason recorded");
});

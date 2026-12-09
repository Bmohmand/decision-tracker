import { expect, test } from "@playwright/test";

test("decision: why it was made, what broke, and the three answers", async ({ page }) => {
  await page.goto("/acme/payments");
  await page.getByTestId("decision-row").filter({ hasText: "urllib3<2" }).click();
  await expect(page).toHaveURL(/\/decisions\/[0-9a-f]+$/);

  await expect(page.getByRole("heading", { level: 1 })).toContainText("urllib3<2");
  await expect(page.getByRole("heading", { level: 1 })).toContainText("STALE");
  await expect(page.getByText("botocore 1.29 breaks on urllib3 2.0")).toBeVisible();

  const broken = page.getByTestId("assumption").filter({ hasText: "botocore is below 1.31" });
  await expect(broken).toContainText("BROKEN");
  await expect(broken).toContainText("==1.29.0");
  await expect(broken).toContainText("==1.31.0");
  const proposal = page.getByTestId("assumption").filter({ hasText: "S3 uploads" });
  await expect(proposal).toContainText("PENDING");
  await expect(proposal.getByRole("button", { name: "Approve" })).toBeVisible();

  for (const name of ["Still valid", "Retire it"]) {
    await expect(page.getByRole("button", { name })).toBeVisible();
  }
  await expect(page.getByText("Supersede")).toBeVisible();
  await expect(page.getByTestId("history")).toContainText("STALE flag in PR #2");
});

test("decision: an unknown id is a 404", async ({ page }) => {
  const res = await page.goto("/acme/payments/decisions/000000000000");
  expect(res?.status()).toBe(404);
});

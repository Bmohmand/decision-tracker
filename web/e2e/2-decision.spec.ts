import { expect, test } from "@playwright/test";

test("decision: why it was made, what broke, and how to answer a PR's STALE", async ({ page }) => {
  await page.goto("/acme/payments");
  await page.getByTestId("decision-row").filter({ hasText: "urllib3<2" }).click();
  await expect(page).toHaveURL(/\/decisions\/[0-9a-f]+$/);

  await expect(page.getByRole("heading", { level: 1 })).toContainText("urllib3<2");
  await expect(page.getByRole("heading", { level: 1 })).toContainText("approved");
  await expect(page.getByRole("heading", { level: 1 })).toContainText("STALE in PR #2");
  await expect(page.getByTestId("stale-banner")).toContainText("If PR #2 merges");
  await expect(page.getByText("botocore 1.29 breaks on urllib3 2.0")).toBeVisible();

  const broken = page.getByTestId("assumption").filter({ hasText: "botocore is below 1.31" });
  await expect(broken).toContainText("FALSE IN PR #2");
  await expect(broken).toContainText("==1.29.0");
  await expect(broken).toContainText("==1.31.0");
  const proposal = page.getByTestId("assumption").filter({ hasText: "S3 uploads" });
  await expect(proposal).toContainText("PENDING");
  await expect(proposal.getByRole("button", { name: "Approve" })).toBeVisible();

  // the STALE comes from an open PR: "still valid" answers it; supersede and retire would change
  // main before the PR merges, so they only appear once the decision is stale on main
  await expect(page.getByRole("button", { name: "Still valid" })).toBeVisible();
  await expect(page.getByRole("button", { name: "Retire" })).toHaveCount(0);
  await expect(page.getByText("Supersede", { exact: true })).toHaveCount(0);
  // both open flags on this pin are listed, the UNDO from PR #1 too
  await expect(page.getByTestId("open-flags")).toContainText("PR #1");
  await expect(page.getByTestId("open-flags")).toContainText("PR #2");
  await expect(page.getByTestId("history")).toContainText("Flagged STALE by PR #2");
});

test("decision: an edge is listed on both ends and links across", async ({ page }) => {
  await page.goto("/acme/payments");
  await page.getByTestId("decision-row").filter({ hasText: "starlette<0.39" }).click();
  await expect(page.getByRole("heading", { level: 1 })).toContainText("starlette<0.39");

  const reliesOn = page.getByTestId("relies-on").getByRole("listitem");
  await expect(reliesOn).toHaveCount(1);
  await expect(reliesOn).toContainText("fastapi==0.115.0");
  await expect(reliesOn).toContainText("requirements.txt");
  // the badge is the fastapi pin's own status; the edge is approved, so nothing marks it
  await expect(reliesOn).toContainText("pending");
  await expect(reliesOn).not.toContainText("pending approval");
  // nothing relies on this one, so that list is not rendered at all
  await expect(page.getByTestId("relied-on-by")).toHaveCount(0);
  await expect(page.getByText("Relied on by")).toHaveCount(0);

  await reliesOn.getByRole("link").click();
  await expect(page.getByRole("heading", { level: 1 })).toContainText("fastapi==0.115.0");
  const reliedOnBy = page.getByTestId("relied-on-by").getByRole("listitem");
  await expect(reliedOnBy).toHaveCount(1);
  await expect(reliedOnBy).toContainText("starlette<0.39");
  await expect(reliedOnBy).toContainText("services/api/requirements.txt");
  // the badge is the starlette pin's status (found by the scan, not approved yet)
  await expect(reliedOnBy).toContainText("pending");
  await expect(reliedOnBy).not.toContainText("pending approval");
  await expect(page.getByTestId("relies-on")).toHaveCount(0);

  await reliedOnBy.getByRole("link").click();
  await expect(page.getByRole("heading", { level: 1 })).toContainText("starlette<0.39");
});

test("decision: an edge an agent proposed is marked pending approval on both ends", async ({
  page,
}) => {
  await page.goto("/acme/payments");
  await page.getByTestId("decision-row").filter({ hasText: "HACK" }).click();
  const reliesOn = page.getByTestId("relies-on").getByRole("listitem");
  await expect(reliesOn).toHaveCount(1);
  await expect(reliesOn).toContainText("RETRY_TIMEOUT_S = 37");
  await expect(reliesOn).toContainText("payments/client.py");
  await expect(reliesOn).toContainText("pending approval");

  await reliesOn.getByRole("link").click();
  await expect(page.getByRole("heading", { level: 1 })).toContainText("RETRY_TIMEOUT_S = 37");
  const reliedOnBy = page.getByTestId("relied-on-by").getByRole("listitem");
  await expect(reliedOnBy).toHaveCount(1);
  await expect(reliedOnBy).toContainText("HACK");
  await expect(reliedOnBy).toContainText("pending approval");
});

test("decision: an unknown id is a 404", async ({ page }) => {
  const res = await page.goto("/acme/payments/decisions/000000000000");
  expect(res?.status()).toBe(404);
});

test("decision: a semgrep check is shown clause by clause, as text", async ({ page }) => {
  await page.goto("/acme/payments");
  await page.getByTestId("decision-row").filter({ hasText: "RETRY_TIMEOUT_S" }).click();
  await expect(page).toHaveURL(/\/decisions\/[0-9a-f]+$/);

  const timeout = page
    .getByTestId("assumption")
    .filter({ hasText: "payments GETs always pass a timeout" })
    .getByTestId("semgrep-check");
  await expect(timeout).toHaveText(
    [
      "language: python",
      "globs: payments/**/*.py",
      "expect: absent",
      "pattern: requests.get(...)",
      "pattern-not: requests.get(..., timeout=$T, ...)",
    ].join("\n"),
  );

  // a pattern holding markup is shown literally, never rendered
  const markup = page
    .getByTestId("assumption")
    .filter({ hasText: "nothing renders" })
    .getByTestId("semgrep-check");
  await expect(markup).toContainText('pattern: render("<img src=x>")');
  await expect(markup).toContainText("pattern-not-inside: def test_$F(...): ...");
  await expect(markup.locator("img")).toHaveCount(0);
  await expect(page.getByTestId("assumption").locator("img")).toHaveCount(0);
});

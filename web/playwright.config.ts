import { defineConfig } from "@playwright/test";

// The smoke tests run the real stack: the demo repo is scanned into SQLite, the API serves it
// with a write token, and the dashboard is built and started against that API.
const API = "http://127.0.0.1:8123";
const WEB = "http://127.0.0.1:3123";
// the same build, started without any way to write: the deployed dashboard with sign-in off
export const READ_ONLY = "http://127.0.0.1:3124";
const env = { ...process.env, DT_API_TOKEN: "e2e-token" } as Record<string, string>;

export default defineConfig({
  testDir: "e2e",
  // one worker, files in name order: the last file changes data
  workers: 1,
  fullyParallel: false,
  forbidOnly: !!process.env.CI,
  reporter: process.env.CI ? "github" : "list",
  use: { baseURL: WEB },
  webServer: [
    {
      command:
        "python ../scripts/seed_dashboard.py --e2e" +
        " --db ../.dt-run/e2e.db --demo ../.dt-run/e2e-repo" +
        " && dt --db sqlite:///../.dt-run/e2e.db serve --port 8123",
      url: `${API}/repos`,
      env,
      reuseExistingServer: false,
      timeout: 60_000,
    },
    {
      command: "npm run build && npm run start -- -p 3123",
      url: `${WEB}/acme/payments`,
      env: {
        ...env,
        NEXT_PUBLIC_API_URL: API,
        DT_DASHBOARD_LOGIN: "e2e",
        // a production build refuses shared-login writes unless this is set (actions.ts)
        DT_DASHBOARD_ALLOW_SHARED_LOGIN: "1",
        // the live example; any other repo needs sign-in in a production build (lib/access.ts)
        DT_PUBLIC_REPOS: "acme/payments",
      },
      reuseExistingServer: false,
      timeout: 180_000,
    },
    {
      // started after the build above, from the same .next output
      command: "npm run start -- -p 3124",
      url: `${READ_ONLY}/acme/payments`,
      env: { ...env, NEXT_PUBLIC_API_URL: API, DT_PUBLIC_REPOS: "acme/payments" },
      reuseExistingServer: false,
      timeout: 60_000,
    },
  ],
});

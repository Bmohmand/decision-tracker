# Dashboard (`web/`)

Three screens on top of the decision-tracker API: the repo overview, one decision, and the
inbox of open flags. Next.js (App Router), TypeScript and Tailwind. The design comes from the prototype
in `docs/design/` (#38).

## Run it locally

From the repo root, with the Python package installed (`pip install -e .`):

```
python scripts/seed_dashboard.py                    # demo repo -> .dt-run/dashboard.db
dt --db sqlite:///.dt-run/dashboard.db serve        # API on http://127.0.0.1:8000
```

In a second terminal:

```
cd web
npm install
npm run dev                                         # http://localhost:3000
```

## Settings

| Variable | What it does |
|---|---|
| `NEXT_PUBLIC_API_URL` | Where the API is. Default `http://127.0.0.1:8000`. |
| `DT_API_TOKEN` | Sent as a bearer token on writes. Needed when the API has the same variable set. Server side only, it never reaches the browser. |
| `AUTH_GITHUB_ID`, `AUTH_GITHUB_SECRET` | A GitHub OAuth app for sign-in ([Auth.js](https://authjs.dev/getting-started/providers/github)). Its callback URL is `<dashboard URL>/api/auth/callback/github`. |
| `AUTH_SECRET` | Encrypts the session cookie. Make one with `npx auth secret`. Changing it signs everyone out. |
| `AUTH_URL` | The dashboard's public URL, e.g. `https://dt.example.com`. Not needed on Vercel, which Auth.js detects. Anywhere else in production (Docker, `next start` behind a proxy), set this or `AUTH_TRUST_HOST=true`, or sign-in fails with `UntrustedHost`. |
| `DT_PUBLIC_REPOS` | Comma-separated `owner/name` repos anyone can view, read-only. The first is the live example on the product page. Every other repo needs GitHub sign-in and read access on GitHub; without either, a production build shows it as not found. Example: `Bmohmand/decision-tracker-demo,Bmohmand/decision-tracker` |
| `DT_DASHBOARD_LOGIN` | Local development only: every visitor acts as this login, with no sign-in. Ignored when GitHub sign-in is set up, and in a production build unless `DT_DASHBOARD_ALLOW_SHARED_LOGIN=1`. |

### Who can change things

Sign-in is [Auth.js](https://authjs.dev) with its GitHub provider. With the three `AUTH_`
variables set, the header has a **Sign in with GitHub** button. Before
any change (approve, resolve, dismiss, write a reason, add an assumption), the dashboard asks
GitHub whether the signed-in person can push to that repo, and only then calls the API with
their login. Without sign-in and without `DT_DASHBOARD_LOGIN`, the dashboard is read-only.

The API still takes the login as text from whoever holds `DT_API_TOKEN`, so keep that token on
the dashboard server only. Moving the check into the API is the rest of #55. See #127.

## API types

`src/lib/schema.d.ts` is generated from `docs/api/openapi.json`:

```
npm run gen:api
```

CI regenerates it and fails if the file changes, so the dashboard cannot drift from the frozen
contract. A contract change then shows up as a type error in `npm run typecheck`.

## Tests

```
npx playwright install chromium     # once
npm run test:e2e
```

Playwright seeds a fresh database from the demo repo, starts the API with a write token, builds
the dashboard and runs one smoke test per screen, plus tests that click Dismiss and Still valid.
The last file merges the demo's PR #2 into its main and runs the push sync
(`scripts/seed_dashboard.py --merge-pr 2`), then checks the stale-on-main page and approves the
decision the merge added. It needs `python` and `dt` on the PATH.

To see the stale-on-main state by hand, run that command with `--db .dt-run/dashboard.db
--demo .dt-run/dashboard-repo` after seeding.

## What the API does not give yet

- A decision only gets the status `stale` once the change is on main (spec 01). While the PR is
  open the dashboard shows "STALE in PR #N" next to the decision's status on main, and that
  comes from the open flags. The inbox has a "Stale on main" group for the other case, filled by
  the push sync (#66). Why a decision went stale is read from its `decision.stale` event; the
  link to its GitHub issue is not in the API.
- There is no "last scanned commit", so the header shows the repo name only.
- The inbox cannot say "looks like an intended version bump" (#29).

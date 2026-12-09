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
| `DT_DASHBOARD_LOGIN` | The login the dashboard acts as when someone clicks Approve, Dismiss or Retire. Unset means read-only: the buttons answer with a note and change nothing. |

`DT_DASHBOARD_LOGIN` is a stopgap. The API takes the login as plain text until there is GitHub
sign-in, so the dashboard uses one fixed login instead of asking the visitor to type one. Leave
it unset on a deployment that strangers can open, or anyone could retire a decision under that
name.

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

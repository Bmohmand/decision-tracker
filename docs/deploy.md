# Deploying the API and the dashboard (#43)

The API runs on Render (free web service, built from the `Dockerfile`), the dashboard on Vercel.
Both redeploy on every merge to `main`. Both read the Supabase `dt` schema, the one the GitHub
Action writes to, so the dashboard shows exactly what the bot has seen.

About 15 minutes the first time. Have these ready:

| Value | Where it's from |
|---|---|
| `DATABASE_URL` | Supabase → Project settings → Database → connection string (the same one as the repo's Action secret) |
| `DT_API_TOKEN` | Make one: `python -c "import secrets; print(secrets.token_urlsafe(32))"`. It goes into both Render and Vercel |

## 0. The schema

The `dt` schema must already be at the latest migration. The Action checks this on every run
(`dt db-status`, exit 3 if it's behind). Today the newest migration is `0002_flags_detail`,
already applied to `dt`. If a later PR adds one, migrate `dt` deliberately, once, from your own
machine (CLAUDE.md: never from agent work):

```
DATABASE_URL=... DT_SCHEMA=dt alembic upgrade head
```

The deploy doesn't run migrations. Render's free plan has no pre-deploy step, and a web
process shouldn't change a shared schema when it boots.

## 1. API on Render

1. Render → **New → Blueprint** → connect `Bmohmand/decision-tracker`. It finds `render.yaml`.
2. It asks for the two secret values: `DATABASE_URL` and `DT_API_TOKEN`. `DT_SCHEMA=dt` and
   `PORT=8000` are already set.
3. **Apply.** The first build takes a few minutes.
4. Check it: `https://<service>.onrender.com/repos` returns JSON with
   `Bmohmand/decision-tracker` (and the demo repo, once its Action has run).
5. Write routes need `Authorization: Bearer <DT_API_TOKEN>`; reads are open, by design.

Redeploys: `autoDeployTrigger: checksPass` redeploys on every push to `main`, after CI passes.

**Cold starts:** a free service sleeps after 15 minutes idle, and the first request after that
takes a while. **Open `/repos` five minutes before the demo.**

## 2. Dashboard on Vercel

1. Vercel → **Add New → Project** → import `Bmohmand/decision-tracker`.
2. **Root Directory: `web`.** The framework (Next.js) is detected.
3. Environment variables (Production and Preview):

   | Name | Value |
   |---|---|
   | `NEXT_PUBLIC_API_URL` | `https://<service>.onrender.com` (no trailing slash) |
   | `DT_API_TOKEN` | the same token as on Render (server side only, never sent to the browser) |
   | `DT_DASHBOARD_LOGIN` | **leave unset** on the public URL. Unset means the buttons are read-only, so a stranger can't approve or retire under that login (web/README.md). Set it only on a deployment you don't share |

4. **Deploy.** Every PR gets a preview deploy, and `main` the production one.

The dashboard fetches the API from the server (`cache: "no-store"`), not the browser, so the API
needs no CORS setting.

## 3. Done when (#43)

- [ ] the public dashboard URL shows the demo repo's decisions, including the STALE one
- [ ] the README links to it
- [ ] a merge to `main` redeploys both with no manual steps

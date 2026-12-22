# Admin: pipelines and shop health

The API's Django admin lives at `/admin/` (on Render:
`https://fashion-finder-api.onrender.com/admin/`). Next to the read-only catalogue
tables it has two pages, linked from the admin home page:

- **Pipelines** (`/admin/pipelines/`): start the Clothes or Deals crawl on GitHub
  Actions, and see the last five runs of each.
- **Shop health** (`/admin/shop-health/`): one row per shop in
  `source_definitions.toml`, with its last check, what it saved, and what changed.

Only active staff users can open them. Starting a run is a POST form with Django's
CSRF protection, and every start is written to the API log
(`fashion_finder_data.admin.audit`: user, pipeline, inputs, run id; never the token).

## Settings on Render

Set these in the Render dashboard: open the `fashion-finder-api` service, then
**Environment**. `render.yaml` lists them with `sync: false`, but Render ignores such
entries when an existing Blueprint syncs, so add them by hand. Saving restarts the
service.

| Variable | Value |
|---|---|
| `FASHION_FINDER_ADMIN_USERNAME` | The admin login name (letters, digits, `@.+-_`). |
| `FASHION_FINDER_ADMIN_PASSWORD` | At least 16 characters. Use a password manager. |
| `FASHION_FINDER_GITHUB_TOKEN` | The fine-grained token from the next section. |
| `FASHION_FINDER_GITHUB_REPO` | Optional. Default `alidin000/fashion-finder-data-pipeline`. |
| `FASHION_FINDER_GITHUB_REF` | Optional. The branch runs start on. Default `main`. |

`render.yaml` also sets two values that the admin login needs behind Render's HTTPS
proxy. A Blueprint sync applies them; otherwise add them by hand too:

| Variable | Value |
|---|---|
| `FASHION_FINDER_CSRF_TRUSTED_ORIGINS` | `https://fashion-finder-api.onrender.com` |
| `FASHION_FINDER_SECURE_COOKIES` | `1` (session and CSRF cookies over HTTPS only) |

Without the CSRF origin, Django refuses the login form with "CSRF verification failed".

### Why the login survives restarts

The free instance loses its files on every deploy and wake-up, and the snapshot it
restores carries no users, sessions or admin log (`src/fashion_finder_data/snapshot.py`).
So `scripts/render-api-start.sh` runs `fashion-finder ensure-admin` after `migrate`. With
both admin variables set, it creates (or updates) that one active staff superuser. The
password is only hashed; it is never printed or logged. A missing or too-short password
skips the admin login and the API starts anyway. Sessions do not survive a restart, so
you log in again after the instance wakes up.

To change the password, change `FASHION_FINDER_ADMIN_PASSWORD`; the restart applies it.

Locally: `FASHION_FINDER_ADMIN_USERNAME=me FASHION_FINDER_ADMIN_PASSWORD=... fashion-finder
--data-dir data ensure-admin`, then open `/admin/` on the local API.

## The GitHub token

The Pipelines page calls two GitHub REST endpoints:

- [Create a workflow dispatch event][dispatch]
  (`POST /repos/{owner}/{repo}/actions/workflows/{file}/dispatches`): starts
  `fashion-finder-clothes.yml` or `fashion-finder-deals.yml` with the inputs `command`
  (discover or refresh), `limit` and `source`.
- [List workflow runs for a workflow][runs]: the last runs, and the check that refuses a
  start while a run is unfinished.

Create a fine-grained personal access token ([GitHub's guide][create-token]):

1. On GitHub: your profile picture, **Settings**, **Developer settings**, **Personal
   access tokens**, **Fine-grained tokens**, **Generate new token**.
2. Name it (for example "Fashion Finder admin") and pick an expiry date.
3. **Resource owner**: `alidin000`.
4. **Repository access**: **Only select repositories**, then
   `fashion-finder-data-pipeline` only.
5. **Permissions**, repository permissions: **Actions: Read and write**. Leave everything
   else at "No access"; GitHub adds Metadata: Read-only itself. The dispatch endpoint
   needs Actions write, the run list Actions read ([permissions per endpoint][perms]).
6. **Generate token**, copy it into `FASHION_FINDER_GITHUB_TOKEN` on Render, and delete
   any copy you made. Renew it before it expires; an expired token shows GitHub's
   "Bad credentials" error on the page.

The token only travels in the `Authorization` header of requests to `api.github.com`,
and those requests never follow a redirect. It is not logged, shown or stored. Without
a token the page still lists runs anonymously (GitHub allows 60 such requests an hour
per IP address, and Render shares addresses), shows "not configured" with these steps,
and the start buttons are off.

### When a start is refused

Both workflows share one concurrency group. A new run waits behind a running one, and
GitHub cancels a waiting run when another run joins the queue. So the page refuses a
start while the same pipeline has an unfinished run (queued, waiting, pending or in
progress), or while the other pipeline has a run that is still waiting. Errors from
GitHub are shown as GitHub wrote them, with the HTTP status.

## Shop checks

At the end of every `collect` (discover) and `refresh` run, the CLI records one check
for **every** selected shop, including shops that saved nothing. Before this, the
catalogue's run log only had rows for shops whose offers reached it (40 of 145 shops in
one run), so failing shops were invisible. A check holds the pipeline (from
`FASHION_FINDER_PIPELINE`, else the shop's department), the command, the run id
(`GITHUB_RUN_ID` on GitHub Actions, else a random id), start and end time, the outcome,
products found and offers saved, HTTP status counts, the stop reason and a short error
summary.

In API mode the CLI sends them to `POST /api/v1/ingest/shop-checks` (the ingest token,
at most 500 checks and 512 KB per request; each check is validated on its own). Locally
they go straight into the `shop_check` table. A failure to store them is reported in the
run summary but never fails a run that saved offers. Each shop keeps its newest 30
checks. The table is part of the published snapshot (counts and reasons, no secrets),
so the history survives a restart once the workflow's snapshot job has run.

### Outcomes

| Outcome | Meaning |
|---|---|
| `ok` | Offers were saved and nothing went wrong. |
| `partial` | Offers were saved, but the shop stopped us part-way, or more than one check in ten failed or was rejected. |
| `blocked` | Nothing saved, and the shop refused us: HTTP 401, 403 or 429, a bot challenge or CAPTCHA, an AI or text-and-data-mining opt-out, or a crawl delay or Retry-After too long to wait. |
| `failed` | Nothing saved, and the shop could not be read: server or network errors, an unreachable robots.txt, or every page an error. |
| `empty` | The shop answered, but nothing was saved: no products found, or a refresh with no offers due ("no offers due"). |

### Columns and change markers

- **Pipeline**: Clothes for `department = "fashion"` shops, Deals for every other
  department, marketplaces (`mixed`) included.
- **Config**: the shop's `status` in `source_definitions.toml`.
- **Saved last / prev.**: offers saved by the last check, and by the previous check of
  the same command (discovery and refresh save very different numbers).
- **Offers now**: active, priced offers that are not sold out. **Deals now**: of those,
  offers whose shop shows a crossed-out regular price (price-history drops are not
  counted here).

Markers (the filter "Changed only" shows shops with any):

- `new`: the shop's first check.
- `recovered`: offers saved again after a blocked or failed check.
- `started failing`: failed after a check that saved offers.
- `now blocked`: blocked, and the previous check was not.
- `big drop`: not failed or blocked, but less than half the offers of the previous
  check by the same command (when that one saved at least 10).

"Failing or blocked only" shows shops whose last outcome is `failed` or `blocked`. Each
row links to the shop's full check history.

A refresh records an `empty` "no offers due" check for every shop it had nothing to
re-check for, without contacting the shop. The page judges each shop by its newest
check that reached it, and shows such later checks as "+N later with nothing due", so a
morning `blocked` result is not hidden by the evening refresh.

[dispatch]: https://docs.github.com/en/rest/actions/workflows#create-a-workflow-dispatch-event
[runs]: https://docs.github.com/en/rest/actions/workflow-runs#list-workflow-runs-for-a-workflow
[create-token]: https://docs.github.com/en/authentication/keeping-your-account-and-data-secure/managing-your-personal-access-tokens#creating-a-fine-grained-personal-access-token
[perms]: https://docs.github.com/en/rest/authentication/permissions-required-for-fine-grained-personal-access-tokens

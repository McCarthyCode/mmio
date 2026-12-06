# Deployment

## Production: DigitalOcean App Platform

Production hosting is a single DigitalOcean App (`app.yaml` at the repo root, App
Platform's native spec format) with one **static site** component, which keeps it on
App Platform's free tier (up to three static-only apps). On every push to `main`
(`deploy_on_push: true`), App Platform's Python buildpack installs
`app/requirements.txt` and runs `python freeze.py build` in `app/`. That script
renders every Flask route once (`/`, `llms.txt`/`.md`, `robots.txt`, and the four
sitemap formats) plus `static/` into `app/build/`, and App Platform publishes those
files. Nothing runs at request time, and there's no image registry in the deploy path.
App Platform deploys whatever lands on `main`; GitHub Actions doesn't gate or run that
deploy. CI on the pull request is what catches a broken build first (see "CI" below).

When you add a Flask route, add it to `PAGES` in `app/freeze.py`, or it won't exist
in production.

### Content-Security-Policy

Cloudflare injects an inline JavaScript Detections script into every HTML page. It
only adds a nonce to that script by parsing the CSP *response header*; a nonce in a
`<meta>` tag isn't supported (see issue #1, which is why the old Flask app generated a
nonce per request). Static sites can't set headers, so a Cloudflare Worker on the
`mattmccarthy.io` zone does it instead (`cloudflare/csp-worker/`). For each HTML
response it:

- generates a fresh nonce;
- removes the `<meta http-equiv="Content-Security-Policy">` tag;
- puts the nonce on every `<script>`, including the one Cloudflare injected;
- sends the policy as a header whose `script-src` is just `'nonce-…' 'strict-dynamic'`;
- sets `Cache-Control: private, no-store`, so a nonce is never served twice.

`'strict-dynamic'` is required: the injected script creates a second inline script
inside a hidden iframe, and only `'strict-dynamic'` trusts scripts created by a nonced
script. Because every `<script>` gets the nonce, the header's `script-src` has no
`'self'` or host allowlist; browsers would ignore one next to `'strict-dynamic'`
anyway. Other responses pass through unchanged.

The meta tag stays in `app/templates/index.html` as the policy for the DO default
domain and local dev. When you add a style, font or connect host, update both the meta
tag and `POLICY` in `cloudflare/csp-worker/src/index.js`. A new script host goes in the
meta tag only; the Worker's nonce covers it.

App Platform doesn't deploy the Worker. The `Deploy CSP Worker` workflow
(`.github/workflows/deploy-worker.yml`) does, on every push to `main` that changes
`cloudflare/csp-worker/`, and from the Actions tab on demand. It runs `wrangler deploy`
with the wrangler version locked in `cloudflare/csp-worker/package-lock.json`, then
checks the live site with `.github/scripts/check_live_csp.py`. It needs the
`production-worker` environment and its two secrets (see "CI and CD settings" below).
To deploy by hand instead, run `npm ci`, `npx wrangler login` and `npx wrangler deploy`
in `cloudflare/csp-worker/`. Its routes are
`mattmccarthy.io/*` and `www.mattmccarthy.io/*`; the redirect domains don't need it. In
the Cloudflare dashboard, set the routes' request-limit failure mode to **Fail open**:
past the Free plan's 100,000 requests a day, requests then skip the Worker and fall back
to the meta tag instead of failing. To roll back, remove the routes or run
`npx wrangler delete`.

App Platform serves static sites from its CDN edge with `Cache-Control` set to 24
hours at the edge and 10 seconds in browsers. Each deploy invalidates the edge cache.

DO's managed layer also terminates TLS and does domain routing, replacing what an
in-repo Nginx container used to do:

- `mattmccarthy.io` (PRIMARY) and `www.mattmccarthy.io` (ALIAS) serve the site directly.
- `mattmccarthy.net`, `mattmccarthy.org`, `mccarthycode.com`, and their `www.` variants
  301-redirect to `https://mattmccarthy.io` via `app.yaml`'s `ingress.rules`, matching
  the previous Nginx `return 301` behavior.

To preview exactly what production will serve:

```bash
cd app && pip install -r requirements.txt && python freeze.py build
python -m http.server 8000 -d build
```

Pushing to `main` rebuilds the code against the spec App Platform already has
stored. It doesn't read `app.yaml` from the repo. To change the components,
domains or redirects, edit `app.yaml`, merge it, then apply it explicitly:

```bash
doctl apps spec validate app.yaml
doctl apps update <app-id> --spec app.yaml
```

Until that runs, App Platform keeps using the previous spec.

### CI

`.github/workflows/ci.yml` runs on every pull request to `main`, on pushes to `main`,
and on demand. Its jobs run in parallel, each with a read-only token and no secrets:

- **Build and check the site:** runs `python freeze.py build` in `app/` on the Python
  version in `app/.python-version`, the same command App Platform runs. Then
  `.github/scripts/check_site.py` checks that every page in `PAGES` was written, every
  local link, `src` and CSS `url()` resolves, every `#fragment` (including the sitemap
  and `llms.txt` links) names an `id` on the page, the sitemaps agree with each other
  and `robots.txt`, and every `integrity=` hash matches the CDN file. Finally the Nu
  Html Checker validates `index.html` (errors only). External links such as LinkedIn
  aren't fetched, because LinkedIn answers bots with HTTP 999.
- **CSP meta tag and Worker policy in sync:** `.github/scripts/check_csp.py` applies
  the rules under "Content-Security-Policy" above.
- **Build the CSP Worker (dry run):** `wrangler deploy --dry-run` bundles the Worker
  and validates `wrangler.toml` without a Cloudflare login.
- **Lint workflows:** `actionlint`.

Two more checks run on each PR to `main`, each in its own workflow so it re-runs
only on the events it cares about:

- **Exactly one release label:** `.github/workflows/release-label.yml`; see
  "Releases" below.
- **Runbook for this PR:** `.github/workflows/runbook.yml` fails unless the PR's own
  changes add or modify `docs/runbooks/NNN.md`, the repo's convention for every PR.
  NNN is the PR number zero-padded to 3 digits (PR 55 → `docs/runbooks/055.md`), so
  `ls docs/runbooks` lists runbooks in PR order. A runbook with that number already
  on `main`, or one the PR deletes, doesn't count. It lists the PR's files with
  `gh api`, so it needs no checkout and its token has only `pull-requests: read`. It
  re-runs on every push and when the PR is edited or retargeted. Dependabot's PRs are
  exempt: they only bump pins, and the skipped job reports as passing.

Both fail red but are advisory: they only block the merge if they're marked required
in `main`'s ruleset (see "CI and CD settings").

Each check runs locally too: `python .github/scripts/check_csp.py`, and
`python .github/scripts/check_site.py app/build` after a build.

Every action is pinned to a commit SHA, and the downloaded tools (Nu Html Checker,
actionlint) to a version and sha256. Dependabot (`.github/dependabot.yml`) proposes
updates monthly. No workflow merges, pushes commits or comments; the release workflow
(below) only creates tags and releases.

### Releases

`.github/workflows/release.yml` publishes a GitHub release for every push to `main`, so
each deploy App Platform makes has a version. It reads the latest `vX.Y.Z` tag (other
tags, such as `pr45-pre-rebase` or ones with leading zeros, are ignored) and bumps it:

- **patch** if the PRs merged since the latest tag carry `release:patch`, or if the
  push had no labelled PR behind it (a direct push);
- **minor** or **major** if one of those PRs carries `release:minor` or
  `release:major`. The highest label wins.
- **nothing** if every PR merged since the latest tag carries `release:none` (and no
  other release label) and no commit came without a PR. The run logs a notice and
  writes "No release" to its summary. Those commits aren't lost: the next release
  starts its notes at the same latest tag, so they're listed there, and
  `release:none` never raises or lowers that release's bump.

Use `release:none` for a PR that changes only docs, config or CI, nothing the
deployed site serves. Anything that changes the site, even a typo on a page, gets
`release:patch` or higher.

Every PR to `main` needs exactly one of `release:patch`, `release:minor`,
`release:major` or `release:none`. `.github/workflows/release-label.yml` checks this
on each PR, and re-checks whenever a label is added or removed: it fails with no
release label or with more than one. It reads the labels from the event payload, so it
makes no API call and its token has no permissions. The check fails red, but it only
blocks the merge if it's marked required in `main`'s ruleset (see "CI and CD
settings"). Dependabot's PRs get `release:patch` from `.github/dependabot.yml`.

A commit counts as a direct push when GitHub links it to no merged PR. Right after a
merge that link can lag, so the workflow asks once more, 15 seconds later, before
counting the commit as a direct push. If it still lags, a `release:none` merge
publishes a patch; delete that release and its tag if it matters (runbook 56).

It then runs `gh release create` on the pushed commit, with GitHub's generated notes
since the previous tag, and marks the release as latest. The tag and release come from
the workflow's own token (`github-actions[bot]`); the job has `contents: write` and
`pull-requests: read`, and nothing else.

The workflow releases a commit only if it comes after the latest tag. A re-run on a
commit that's already released, or an old run finishing late, does nothing. If the
latest tag isn't on `main`'s history at all (a tag made by hand on another branch, or a
tagged commit dropped by a force-push), the run fails with an error rather than
skipping, so releases can't stop unnoticed. Runs share one concurrency group, so
versions follow push order. GitHub keeps only one run waiting in that group, though: if
several pushes land while a release is running, the middle ones are skipped. The next
release's notes cover their changes, and its bump reads the labels of every PR merged
since the latest tag, so a skipped PR's label still counts.

To release by hand, or to pick the bump for a push that had no PR, run **Release**
from the Actions tab and choose `patch`, `minor` or `major`. It releases the head of
`main` if that isn't released yet, even if every PR since the latest tag is
`release:none`. There's no `none` choice. Choosing `auto` by hand follows the label
rules and can publish nothing; pick `patch`, `minor` or `major` to force a release.

### CI and CD settings

These live in GitHub and Cloudflare, not in the repo:

- **Environment `production-worker`** (Settings → Environments), with deployment
  branches limited to `main`, holding two secrets:
  - `CLOUDFLARE_API_TOKEN`: the Account API token `mmio-deploy-worker`, with two
    permission policies and nothing else: "Entire Active account" → Workers Editor,
    and zone `mattmccarthy.io` → Workers Routes Write. No expiration, all IPs
    allowed. Workers Editor is account-level, so it does nothing in a zone-scoped
    policy. Editing the token's permissions keeps its value, so the secret doesn't
    need updating. Runbook 49 has troubleshooting.
  - `CLOUDFLARE_ACCOUNT_ID`: the account ID, not the zone ID ("Account ID" in the
    zone's Overview sidebar).
- **Labels `release:patch`, `release:minor`, `release:major` and `release:none`**
  (Issues → Labels), for the release workflow and the release-label check.
  Dependabot's config refers to `release:patch`, so it must exist.
- **Required status checks:** the "Protect default branch" ruleset can require the CI
  jobs, the "Exactly one release label" check and the "Runbook for this PR" check
  before merging. Without that, they report but don't block.

### History

This setup replaced a manual EC2 + Nginx flow (`docker compose down && docker compose
up -d` on the host, TLS certs mounted from an untracked `nginx/ssl/` directory). See
issues #7, #8, #28, #35 and their linked PRs for the full migration history — #35 is
the issue this deployment closes.

## Local development

```bash
git clone https://github.com/mccarthycode/mmio.git
cd mmio
docker compose up
```

The site is available at [http://localhost:8080](http://localhost:8080). `docker-compose.yaml`
bind-mounts `./app` into the container and runs Flask's debug server directly. The
`Dockerfile` is now only used for this local setup; production doesn't build it.

To run in the background: `docker compose up -d`. To stop: `docker compose down`.

## OpenCode

> [!CAUTION]
> DEPRECATED ([#32](https://github.com/McCarthyCode/mmio/issues/32))

For more info on initial implementation, see [#9](https://github.com/McCarthyCode/mmio/issues/9).

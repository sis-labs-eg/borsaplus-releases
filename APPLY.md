# Borsa Plus jobs: apply instructions

Target: `sis-labs-eg/borsaplus-releases`, branch `main`.
Content of this package: `jobs/` (8 python files) and `.github/workflows/` (5 new workflows).

## Apply

From the tar:

    tar xzf borsaplus-jobs-2026-12-02.tar.gz -C /path/to/borsaplus-releases
    cd /path/to/borsaplus-releases
    git add jobs .github/workflows APPLY.md
    git commit -m "jobs: Borsa Plus pipelines on GitHub Actions cron (WIF, no secret)"
    git push origin main

From the bundle (keeps the exact commit):

    git fetch /path/to/borsaplus-jobs-2026-12-02.bundle main:jobs-ci
    git merge --ff-only jobs-ci     # or: git cherry-pick the commit
    git push origin main

## What runs

| workflow | cron (UTC) | Cairo | script |
|---|---|---|---|
| news-hourly | `7 * * * *` | every hour at :07 | `jobs/news_hourly.py --max-age-hours 12 --disc-days 3` |
| session-scan | `15 13 * * 0-4` | 15:15 Sun-Thu | `jobs/daily_scan.py` |
| calls | `45 14 * * 0-4` | 16:45 Sun-Thu | `jobs/calls.py --snap` |
| content-sync | `30 14 * * *` | 16:30 daily | `jobs/content_sync.py` |
| watchdog | `*/30 * * * *` | every 30 min | `jobs/watchdog.py` |

GitHub cron is UTC; Cairo is UTC+2. Sunday is `0` in GitHub cron.

## Auth: already done, no secret needed

Every workflow uses `permissions: id-token: write` and `google-github-actions/auth@v2` with:

    workload_identity_provider: projects/150771593693/locations/global/workloadIdentityPools/github/providers/github
    service_account: firebase-adminsdk-fbsvc@borsa-plus-f0779.iam.gserviceaccount.com

The pool and provider exist (issuer `https://token.actions.githubusercontent.com`, mapping
`google.subject = assertion.sub`, condition `assertion.repository == 'sis-labs-eg/borsaplus-releases'`)
and the service account already carries `roles/iam.workloadIdentityUser` for the principalSet
`principalSet://iam.googleapis.com/projects/150771593693/locations/global/workloadIdentityPools/github/attribute.repository/sis-labs-eg/borsaplus-releases`.
Do not add a secret and do not commit a key.

`jobs/fcm_tok.py` gets its token from `google.auth.default()`, which picks up the credentials file
the auth action writes. The old service-key path is kept only as a local fallback and needs
`jobs/.fcm-sa.json`, which must never be committed.

## State lives in Firestore

Runners are disposable, so nothing is kept on disk between runs:

- `ops_state/news_hourly_seen` - the seen map for news_hourly (was `news_hourly_seen.json`)
- `ops_state/calls_state` - the calls log (was `calls_state.json`; `calls/latest` is still written for the app)
- `ops_state/news_health` - written by news_hourly each run: `fail_streak`, `last_success`, `last_posted`, `last_run`
- `ops_alerts/watchdog` - written by the watchdog each run: severity, message, measured ages

Local files are still written when present, purely as a fallback for manual runs.

## Watchdog behaviour

Red run plus `ops_alerts/watchdog` when: the feed is older than 3h during market hours
(Sun-Thu 10:00-16:00 Cairo), the feed is dead 12h+, `scan/latest` is older than 26h on a session day,
`calls/latest` has no timestamp, or news publish failed three runs straight.
Routine staleness is a red run, never a ping.

Phone push is **off**: no topic is wired and the workflows set no `BP_ALERT_*` variables, because
topic `all` reaches every Borsa user and no user notification has been approved. The code can still
push when `BP_ALERT_PUSH=1` and `BP_ALERT_TOPIC=<topic>` are set deliberately.

## Not in this package

`funds_nav.py` stays with the app agent (needs a browser).

`session_scan.py`, `index_daily.py`, `earnings_watch.py` and `sharia_refresh.py` are now in `jobs/`
too (committed 2026-12-02), with `fund_scan.py`, `fund_extras.py` and the `fund_extras.json`
snapshot that `earnings_watch.py` needs. None of the four has a workflow file yet, so they do not
run on cron until one is added: `session_scan.py` (16:30 Sun-Thu, writes `session/latest`),
`index_daily.py` (16:30 Sun-Thu, writes `idx/EGX30`), `earnings_watch.py` (Sunday morning) and
`sharia_refresh.py` (monthly, 1st).

Note the two things a cron run needs that disk cannot give it: `earnings_seen.json` state now lives
in Firestore (`ops_state/earnings_seen`), and `fund_extras.json` is a static snapshot in the repo
that must be refreshed when company profiles change.

## After pushing

    gh workflow run news-hourly --repo sis-labs-eg/borsaplus-releases
    gh run list --repo sis-labs-eg/borsaplus-releases --workflow news-hourly --limit 3

Expect: `pool N unique ... posted X, dead links 0` and exit 0.

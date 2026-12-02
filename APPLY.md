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
Phone push (FCM topic `all`, channel `bp_alert`) only for the last two cases: feed dead 12h+ and
three consecutive publish failures. Routine staleness is a red run, never a ping.

## Not in this package

`funds_nav.py` stays with the app agent (needs a browser). `session_scan.py`, `index_daily.py`,
`earnings_watch.py` and `sharia_refresh.py` are still held by the app agent; `daily_scan.py` and
`content_sync.py` here cover the session scan and the content rebuild in the meantime.

## After pushing

    gh workflow run news-hourly --repo sis-labs-eg/borsaplus-releases
    gh run list --repo sis-labs-eg/borsaplus-releases --workflow news-hourly --limit 3

Expect: `pool N unique ... posted X, dead links 0` and exit 0.

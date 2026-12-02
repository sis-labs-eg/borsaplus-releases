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
| earnings-watch | `12 7 * * 0` | Sunday 09:12 | `jobs/earnings_watch.py` |
| sharia-refresh | `10 8 1 * *` | 1st, 10:10 | `jobs/sharia_refresh.py --check` (+ merge of a committed `jobs/sharia_input.json`) |
| session-scan | `15 13 * * 0-4` | 15:15 Sun-Thu | `jobs/daily_scan.py` |
| session-docs | `32 14 * * 0-4` | 16:32 Sun-Thu | `jobs/session_scan.py`, `jobs/index_daily.py` |
| content-sync | `35 14 * * *` | 16:35 daily | `jobs/content_sync.py` |
| calls | `45 14 * * 0-4` | 16:45 Sun-Thu | `jobs/calls.py --snap` |
| hero-live | `10,40 8-13 * * 0-4` | 10:10-15:40 Sun-Thu | `jobs/hero_live.py` |
| watchdog | `*/30 * * * *` | every 30 min | `jobs/watchdog.py` |

No two workflows start in the same minute: watchdog owns `:00`/`:30`, news owns `:07`.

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

`session_scan.py`, `index_daily.py`, `earnings_watch.py` and `sharia_refresh.py` are in `jobs/`
too (committed 2026-12-02), with `fund_scan.py`, `fund_extras.py` and the `fund_extras.json`
snapshot that `earnings_watch.py` needs, and each now has a workflow (see the table).

`hero_live.py` keeps the home hero card on the live feed during a session without an app build: the hero
reads `session/latest` first and only falls back to the live feed when `i30` is absent, so this job removes
`i30`/`c30` while a session is live (Mubasher's EGX30 `priceDate` is today) and before the close is written.
`session_scan.py` writes them back at 16:32, so the close label returns by itself. Nothing else in the doc
changes; the session summary card does not read those two fields.

`sharia_refresh.py` cannot read its sources itself: those pages need a browser, so the monthly
reading stays with the app agent and arrives as `jobs/sharia_input.json`. The workflow checks
freshness every month and merges that file when it is committed.

Note the two things a cron run needs that disk cannot give it: `earnings_seen.json` state now lives
in Firestore (`ops_state/earnings_seen`), and `fund_extras.json` is a static snapshot in the repo
that must be refreshed when company profiles change.

## After pushing

    gh workflow run news-hourly --repo sis-labs-eg/borsaplus-releases
    gh run list --repo sis-labs-eg/borsaplus-releases --workflow news-hourly --limit 3

Expect: `pool N unique ... posted X, dead links 0` and exit 0.

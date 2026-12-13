# Phase 2 Paper Observation Log

Use this log to decide whether the baseline can pass the Phase 2 gate in
[the roadmap](roadmap.md): several weeks of stable, unattended operation with no
operational surprises. This is an operational validation, not a profit target.

## Observation period

- Start date (first scheduled run observed):
- Target review date (at least several weeks later):
- Paper account:
- Deployed commit SHA:
- VPS region / time zone:
- Expected schedule: 22:30 UTC daily (05:30 ICT the following day)
- Strategy: buy and hold SPY, monthly top-ups, 5% cash buffer, no sells

Do not record API keys, passwords, SSH private keys, bot tokens, or other
credentials here. Record only the paper account and operational observations.

## Daily runs

Record every cron invocation, including weekends, holidays, skips and failures.
Use the US session date from the log separately from the local observation date.
For skipped runs, mark Telegram as `N/A` when no alert is expected.

| Observed at (ICT) | US session date | Status | Telegram (Y/N/N/A) | SPY close | Equity | Cash | SPY quantity | Matches Alpaca? | Orders/fills or notes |
|---|---|---|---|---:|---:|---:|---:|---|---|
| | | | | | | | | | |
| | | | | | | | | | |
| | | | | | | | | | |

Expected statuses include `completed`, `not_trading_day`,
`already_completed`, and `FAILED`. A `before_close` status should not normally
occur with the configured cron schedule; investigate if it does.

## Incidents and anomalies

Record any failure, unexpected alert, missing run, data discrepancy, rejected
order, unexpected order, or manual intervention. Include what alerted you and
how you verified the cause. Never paste secrets or full environment contents.

| Date/time (ICT) | What happened | How detected / alert received? | Root cause | Fix or action | Resolved? |
|---|---|---|---|---|---|
| | | | | | |
| | | | | | |

## Deployments

| Date/time (ICT) | Commit SHA | Reason | Workflow result | Smoke test passed? | Rollback? | Notes |
|---|---|---|---|---|---|---|
| | | | | | | |
| | | | | | | |

## Monthly decisions and orders

Record the decision and subsequent broker outcome. The fixed client order ID
should be `bh-YYYY-MM-SPY-buy`; there must not be a second monthly buy or any
sell.

| Month | Decision date | Decision (buy quantity / no buy) | Client order ID | Final order status | Filled quantity | Average fill price | Notes |
|---|---|---|---|---|---:|---:|---|
| | | | | | | | |
| | | | | | | | |

## Recovery and operations drills

Only run drills deliberately and record the time and result. Do not simulate a
failure by placing or modifying broker orders.

| Drill | Date/time (ICT) | Preparation / expected result | Actual result | Pass? | Follow-up |
|---|---|---|---|---|---|
| Redeploy current version / rollback to previous SHA / restore current | | Both versions pass the read-only smoke test; the intended image is current | | | |
| VPS reboot | | Cron and the next scheduled run work after reboot | | | |
| Missed scheduled run | | Next run recovers without a duplicate order | | | |
| SQLite backup and restore check | | Backup opens and contains expected run and decision records | | | |

## Weekly review

Complete once per week. Attach or reference evidence such as the workflow run,
cron log timestamp, or Alpaca dashboard check; do not copy credentials or
secret-bearing configuration.

| Week ending | Trading-day runs accounted for? | Account/position reconciliation clean? | Unexpected orders or sells? | Alerts and logs clean? | Disk / backup checked? | Notes / action items |
|---|---|---|---|---|---|---|
| | | | | | | |
| | | | | | | |
| | | | | | | |

## Phase 2 gate review

- Observation start / end:
- Total observation duration:
- Scheduled trading-day runs:
- Missed or failed runs (include incident references):
- Duplicate or unexpected orders / any sells:
- Account, positions, decisions and fills reconciled with Alpaca:
- Recovery drills completed and results:
- Unresolved issues:
- Decision: `PASS` / `CONTINUE OBSERVING` / `FIX AND RESTART AFFECTED PERIOD`
- Rationale and next action:

Pass only when operation has been stable for several weeks, there are no
unexplained missed runs or unexpected orders, and all discrepancies and drills
have documented outcomes. If a change affects the run path, broker, strategy,
or recovery behavior, document it and restart the observation period for the
affected behavior.

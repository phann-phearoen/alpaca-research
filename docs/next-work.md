# Work During Paper Observation

Keep the Phase 2 paper run unchanged while it earns several weeks of reliable
operation. The observation and pass criteria are in the
[observation log](observation-log.md). Do not change the strategy, `run.py`,
broker adapter, order handling, or live schedule during this period.

## Do now: foundation reliability

Implement and deploy as one small, tested batch. These changes must not alter
trading decisions or orders. Record the deployment and continue observing;
restart the observation period only if the trading or recovery behavior changes.

- [ ] **Missed-run alert:** add an external heartbeat (for example,
  Healthchecks.io). The code uses a VPS-only ping URL file and checks in only
  after a valid successful daily-run status; configure the service to alert if
  it is late. A missing or invalid ping file never blocks the trading run; it
  skips the check-in and alerts. It receives no trading data. Provision the
  check and verify timeout and recovery on staging.
- [ ] **Prevent overlapping jobs:** use `flock` for daily-run and backup cron
  commands; log and alert clearly if a lock is already held.
- [ ] **Rotate logs:** configure bounded rotation for `cron.log` and
  `backup.log`, retaining enough history for incident investigation.
- [ ] **Strengthen deploy smoke test:** without placing orders or depending on
  market availability, verify the image can open the configured database and
  load the market calendar before promoting it to `current`. The deploy-time
  check now runs with networking disabled and the database mounted read-only.
- [ ] **Control reboots:** document a maintenance window away from 22:30–23:30
  UTC; verify cron and Docker resume after a planned reboot.
- [ ] Verify the changes on a test VPS/container, deploy, and record the
  workflow SHA and results in the observation log.

The code and workflow changes are implemented; checkboxes remain open until the
Healthchecks.io check is provisioned and the staging/production drills pass.

## Build alongside observation: Phase 3 research framework

Keep this work offline and isolated from the deployed app. It may read copied
or existing Parquet data, but must not import broker adapters, access
credentials, submit orders, or write to the paper database.

- [ ] Define a reproducible experiment format: strategy/config, symbols,
  data range, code version, assumptions and results; retain failed experiments.
- [ ] Specify chronological train / validation / test periods before trying
  candidates. Never tune against the final test period.
- [ ] Implement a simple event-driven backtest with explicit, configurable
  spread, slippage and fees; document assumptions and limitations.
- [ ] Add portfolio accounting and comparable metrics: total and annualized
  return, volatility, maximum drawdown, turnover and trade count.
- [ ] Reproduce the current buy-and-hold SPY baseline, including monthly
  top-ups and the 5% cash buffer. Compare its simulated decisions and holdings
  with the paper run as a framework validation, not a profit test.
- [ ] Add focused tests for order timing, cash, costs, splits/dividends,
  portfolio value and reproducibility.

**Phase 3 gate:** independent runs reproduce the same results, the baseline
matches its specification, costs and data boundaries are explicit, and the
evaluation process is trusted before strategy search begins.

## Sequence and guardrails

1. Provision the Healthchecks.io check, then verify the reliability batch on
   staging.
2. Deploy it and verify heartbeat timeout/recovery, lock behavior, rotation,
   smoke-test failures, and reboot recovery. Continue daily observation.
3. Design and build the offline research framework in a separate branch or
   package. Do not deploy it to the VPS.
4. Review the Phase 2 observation gate before starting Phase 4 strategy
   research. Do not add candidate-strategy orders to the paper system meanwhile.

Record incidents, deploys, drills and the eventual gate decision in the
[observation log](observation-log.md). Keep Phase 1 learning and the roadmap's
periodic reviews in parallel.

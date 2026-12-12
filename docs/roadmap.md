# Automated Trading Project: High-Level Roadmap

## Purpose

Build an automated trading system as a disciplined learning project. Start with paper trading, learn the domain, and move to real money only if the evidence justifies it. Stopping at any stage is an acceptable outcome.

## Guiding Principles

- **Learn first, earn later.** Early success is measured in understanding and a reliable system, not profit.
- **Evidence over enthusiasm.** A strategy earns the right to the next stage only by passing its gate.
- **Safety by design.** Real-money trading is off by default and requires a deliberate, explicit decision.
- **Beat the simple alternative.** Any strategy must outperform a plain buy-and-hold index portfolio after costs and taxes, or it isn't worth running.
- **Small and slow.** Start simple, change one thing at a time, scale only after results match expectations.

## Phases

### Phase 0: Foundations
Set up the project, tooling, and development workflow. Build a dependable connection to the paper trading broker, with the system designed so the broker can be swapped later.

**Gate:** The system can reliably read account information and positions, and mistakes cannot reach real money.

### Phase 1: Learn the Domain
Study the essentials: how orders work, what costs do to returns, how risk and drawdowns behave, and why backtests mislead. Run alongside Phase 0.

**Gate:** Comfortable explaining why a good backtest might still fail live.

### Phase 2: Baseline Strategy on Paper
Run a deliberately simple, well-known strategy end to end, unattended, on a paper account. The goal is to exercise the whole pipeline: data, decisions, orders, recovery from failures, and monitoring. This strategy also becomes the benchmark for everything later.

**Gate:** Several weeks of stable, unattended operation with no operational surprises.

### Phase 3: Research Framework
Build the means to evaluate ideas honestly: realistic costs, out-of-sample testing, and a record of every idea tried, including failures.

**Gate:** Trust in the evaluation process itself.

### Phase 4: Strategy Research
Explore a small number of candidate approaches, one or two at a time. Optionally explore AI/LLM-based signals as a research input, kept separate from order execution. Expect most ideas to be rejected.

**Gate:** At least one candidate that clearly beats the baseline under realistic assumptions, or an informed decision to stay with the baseline or stop.

### Phase 5: Extended Paper Validation
Run the best candidate on paper for a meaningful period. Compare live behavior against what testing predicted, and investigate any gap.

**Gate:** Paper results consistent with expectations over a sufficient period.

### Phase 6: Live Readiness
Prepare for real money without committing it yet:
- Choose and set up the live broker and handle the account funding process
- Understand tax and regulatory obligations for your location
- Define risk limits, loss limits, and a clear shutdown plan
- Validate the new broker connection against the existing system

**Gate:** All preparation items complete, with a written go/no-go decision.

### Phase 7: Small Live Trial
Trade with a small amount of money you can afford to lose completely. Watch closely and compare against paper results.

**Gate:** Live results consistent with expectations over a sufficient period.

### Phase 8: Operate, Review, Decide
Scale cautiously, or don't. Review performance regularly, maintain the system, and retire strategies that stop working.

## Stop Conditions

Pause or stop the project if:
- No candidate beats the baseline after realistic costs
- Live results diverge significantly from validated expectations
- Losses reach the predefined limit
- The time or stress cost outweighs the learning value

## Parallel Tracks

- **Engineering quality:** testing, monitoring, and security throughout
- **Learning log:** record decisions, experiments, and lessons
- **Periodic review:** reassess goals and expectations at each gate

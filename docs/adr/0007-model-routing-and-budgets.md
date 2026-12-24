# 0007. Model routing and autonomous budgets

- **Status:** accepted, 2026-12-16
- **Delivered in:** v0.5.0
- **Amended by:** [0012](0012-email.md) (the daily cap for autonomous work arrives in v0.4.0), [0014](0014-models-chosen-by-role.md) (the owner chooses the model of each role)

## Context

An agent that runs all day can spend money while nobody is looking. Most events are noise and need no model.

## Decision

Three steps, each used only if the previous one cannot decide:

1. Deterministic rules: sender, headers, calendar, quiet hours.
2. A cheap model that classifies into a fixed schema.
3. A reasoning model that plans or writes.

- Routing picks a model by role from the catalog, and the choice is recorded. It is not a fallback: if the chosen model fails, the job is retried or reported, never silently switched.
- Only models whose live access has been verified can be routed to.
- Autonomous work has its own daily cap, separate from the monthly budget, so it cannot use up what the owner needs for chat.
- Provider-side prompt caching is used, and cached input is priced at its own rate.

## Trade-offs

A cheap model misclassifies some events. Quality is measured on a synthetic labelled set, and an uncertain result goes up a step instead of being discarded.

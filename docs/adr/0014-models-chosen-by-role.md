# 0014. The owner chooses the model of each role

- **Status:** accepted, 2026-12-24
- **Delivered in:** v0.5.0
- **Amends:** [0007](0007-model-routing-and-budgets.md)

## Context

[0007](0007-model-routing-and-budgets.md) says that CIELITH picks a model by role from the catalog, among those whose live access has been verified. No model in the catalog is marked that way, because that depends on the keys of each installation. An automatic choice could also send email to a provider the owner did not choose.

## Options

1. CIELITH picks from the catalog, as in 0007.
2. The owner chooses a model for each role in Settings.

## Decision

Option 2. Email is the only autonomous work today, and it has two roles:

- **Sort:** the cheap model of step 2 in 0007.
- **Write:** step 3. It writes the drafts the owner asks for and looks once more at each email the first model could not sort, after sorting the rest and within the same daily limit. If none is chosen, the first model does everything except the second look.

The chat keeps the model the owner chose for it. The rest of 0007 stands: a failed model is never replaced by another, and each usage record says which one was used.

## Trade-offs

- The owner has to choose well: an expensive writer can use up the daily limit with a few doubtful emails.
- A stranger can write emails that look doubtful on purpose to spend that limit. It cannot go over it, and sorting goes first.
- The labelled set that 0007 asks for, to measure quality, needs paid calls and is still to be done.

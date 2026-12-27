# 0022. Drafts before they are asked for, notices before events, and problems that reach the owner

- **Status:** accepted, 2026-12-27
- **Delivered in:** v0.11.0
- **Amends:** [0002](0002-v1-scope.md) (webhooks wait until after v1.0), [0012](0012-email.md) (a draft can be written before the owner asks), [0013](0013-installable-app.md) (two more kinds of notification)

## Context

A review before v1.0 found three gaps in the loop of [0002](0002-v1-scope.md):

- The agent finds the email that matters, but proposes nothing until the owner asks.
- The calendar only answers questions. Nothing says that an event is about to start.
- When something stops working (the mail password, a copy, the sorting of email, a reply that did not leave), only the bell knows, and some failures were only in the log. An agent that watches must also say that it has stopped watching.

Webhooks, the other source of [0002](0002-v1-scope.md), open the server to calls from outside, and nobody has asked for one.

## Options

**The draft**

1. Only when the owner asks, as now.
2. For each email that needs a reply, if the owner turns it on.

**The calendar**

1. The mail process looks at it. It already waits for the network, but it does not exist without email.
2. The worker looks at it, in a thread of its own.

## Decision

Option 2 in both.

- **Proposed drafts** are off until the owner turns them on in Settings. After each check, the mail process has the model that writes prepare one draft for each email of the last 2 days that needs a reply and that nobody has started to answer. It tries once for each. The model gets what it gets when the owner asks, without instructions: that email and the owner's name, and no tools. The draft says that CIELITH wrote it, never takes the place of something of the owner's, and leaves only as [0012](0012-email.md) says: with the approval of its exact content.
- **Their cost** counts for the daily limit, and they can reach only half of it. The rest is for sorting, which matters more.
- **Notices before events** are on, 15 minutes before, for whoever has a calendar set up; Settings changes the time or turns them off. The worker looks every minute, over the copy of 5 minutes that the calendar already kept. An event of the whole day has no notice. One that falls in the quiet hours is not told later, when it has already started. No model takes part.
- **Problems** go to the bell and to the devices, at the end of the quiet hours, once for each problem and not for each attempt. The notification says that something needs the owner, never what. While email cannot be sorted, what arrives is kept waiting and sorted when it can be, however long it takes.
- **Webhooks** wait until after v1.0.

## Trade-offs

- With proposed drafts on, the text of every email that needs a reply goes to the provider of the model that writes, also when the owner would not have answered.
- A deceived model can write a proposed draft that the owner did not ask for. It is still only a draft, but the owner has to read it with that in mind.
- The titles of the events that were announced are stored in the database. Until now, nothing of the calendar was.
- The worker now has the private link of the calendar, which only the backend had.
- An event created or moved in the last 5 minutes can be missed.

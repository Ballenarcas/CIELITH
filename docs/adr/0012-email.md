# 0012. Email: access, reading, drafting and sending

- **Status:** accepted, 2026-12-22
- **Delivered in:** v0.4.0
- **Amends:** [0007](0007-model-routing-and-budgets.md)
- **Amended by:** [0015](0015-import-older-email.md) (older email is imported when the owner asks), [0022](0022-work-ahead-and-problems.md) (a draft can be written before the owner asks, if they turn it on)

## Context

Email is the first real external source and the first effect that cannot be undone. Anyone can write to the owner, so its text is hostile until proven otherwise. For the first time a model also runs while nobody is looking.

## Options for access

1. IMAP and SMTP with an app password: the standard library is enough, and any provider that accepts a password works. The password opens the whole mailbox.
2. The Gmail API with OAuth: narrower permissions, but the ones needed are restricted. An application that is not verified must be authorized again every 7 days, and only Gmail works.

## Decision

Option 1, for one mailbox configured in the environment and bound to one account, like the calendar.

- **Reading:** the inbox is opened read-only and messages are fetched without marking them as read. The code has no command that moves, marks or deletes. Reading starts when the mailbox is connected: older email is never imported.
- **Its own process:** email never delays reminders, and only that process receives the password.
- **Isolation:** the model that reads an email has no tools and returns validated, typed fields. The chat assistant sees those fields, the sender and the subject, never the body, and its turn is then marked as in [0005](0005-risk-tiers-and-approvals.md).
- **Drafts** are written when the owner asks. The model that writes sees that email and the owner's instructions, never tasks or memories, so it has nothing private to leak.
- **Sending** is L2. Only replies, to an address fixed by code and never by a model. The approval covers the exact recipient, subject, text and files. It is given on the Email page, works for one attempt and lapses if the reply has not left in 15 minutes.
- **Attachments** are added by the owner only and never reach a model, not even by name. They can take 15 MB together and are kept in the database only while they are needed: until the reply is sent, its draft is deleted or 30 days pass. The approval covers the content of each file, by its hash, which is checked again before sending. Those that arrive are listed by name and not opened.
- **At most once:** if the process stops while a message is being sent, the outcome is unknown. It goes to review and is never sent again automatically ([0004](0004-postgres-durable-queue.md)).
- **Spending:** the daily cap for autonomous work moves here from v0.5.0, because v0.4.0 is the first release that spends without the owner present. Email uses a model chosen for it, and none until then.
- **Retention:** the text of an email is erased after 30 days. The sender, subject and date stay.

## Trade-offs

- Outlook.com accepts only OAuth, so it does not work. Work and school accounts may forbid app passwords.
- The app password sits in `.env` and can do more than the code does. A separate mailbox limits the damage.
- SMTP does not say whether the provider keeps a copy of what is sent. Gmail does; with others, a reply left for review can only be cleared up by asking the recipient.
- Rules decide that newsletters and automatic notices need no model. A sender can imitate one, which only hides its own email from the model: the owner still sees it.

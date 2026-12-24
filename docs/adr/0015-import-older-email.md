# 0015. Import older email when the owner asks

- **Status:** accepted, 2026-12-24
- **Delivered in:** v0.6.0
- **Amends:** [0012](0012-email.md)

## Context

[0012](0012-email.md) starts reading when the mailbox is connected and never imports older email. The Email page is therefore empty on the first day, and an email that was already waiting for a reply cannot be answered from CIELITH.

## Options

1. Keep 0012: only what arrives after connecting.
2. Import the last days automatically when connecting.
3. Import them when the owner asks, for a period they choose.
4. Import files exported from another mail program.

## Decision

Option 3, from the inbox that is already connected.

- **Period:** the last 7 or 30 days, and at most 500 emails, the newest first. The page says if some were left out.
- **Who does it:** the page only records the request. The mail process carries it out, because it is the only one with the password. The inbox is still opened read-only.
- **No duplicates:** an email that is already stored is skipped, so an import that was interrupted can be repeated. It never changes the position from which new email is read.
- **No model, no notices:** an email more than two days old is not sorted, announced or sent to any provider. A model sees it only if the owner asks for a draft.
- **The rest of 0012 applies:** the text is untrusted, it is erased 30 days after it is stored, and a reply needs the same approval.

## Trade-offs

- Imported emails have no category or summary, so the owner has to look through them.
- Up to 30 more days of private text are kept in the database and its backups.
- Only the inbox is read: archived email is not found.
- Exported files are left out. They would need a parser for each format, and a reply needs an email from the connected mailbox.

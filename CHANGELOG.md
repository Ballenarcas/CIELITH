# Changelog

The format follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/) and versions follow [Semantic Versioning](https://semver.org/).

## [Unreleased]

## [0.11.1] - 2026-12-31

On a homelab with Portainer it installs itself. On your computer, pull and run `docker compose up --build -d`. There are no migrations, no new variables and no new version of the apps.

### Fixed

- An answer was cut after 2 minutes of silence, or 4 in all, although the model was still thinking. Now it can think for 10 minutes without a word, and you can stop it whenever you want.
- In the chat, what the assistant changed or asks you to approve goes before the text that it writes afterwards, not under it. A change whose answer was lost stays next to its question instead of at the end of the conversation for ever.

### Security

- The web server of the homelab goes from nginx 1.29.8 to 1.31.7, which closes several published flaws.

## [0.11.0] - 2026-12-27

It tells you when something stops working, and does more of the work before you ask.

On a homelab with Portainer it installs itself, after saving a copy of the database. On your computer, pull, run `docker compose up --build -d` and then `docker compose exec backend alembic upgrade head`: there is one migration, `0033`, which adds columns and changes how a device is tied to its session. There are no new variables. The Android app has two new kinds of notification: install `cielith.apk` again to see what they are, or they only say that something waits for you.

If you have a calendar, notices 15 minutes before each event are on. You can change it in Settings.

### Added

- A notice before each event of your calendar, 5 to 60 minutes before, in the bell and on your devices. Not for events of the whole day or during quiet hours.
- Drafts before you ask for them: turn it on under Email in Settings, and each email that needs a reply will already have one. They say that CIELITH wrote them, never replace yours, use at most half of the daily limit and are only sent if you approve them. Off by default.
- Reminders on the home page: write one or delete it without going through the chat.
- Talk, a button on the home page that starts listening right away.
- Notices in the bell open what they are about, such as the email that needs a reply, and one button marks them all as read.
- Before you approve a change to a task or a memory, the card shows what it has now next to what it would have.
- Account, in Settings: change your password, and sign out your other devices if you lose one. A lost device also stops getting notices.

### Changed

- When something stops working, your devices are told too, not only the bell: the daily copy, a background task, the password of your email, a reply that did not leave or email that cannot be sorted. It waits for the end of the quiet hours.
- Email that could not be sorted, because of the daily limit or because the provider was down, is sorted when it can be, even days later. Before, it was forgotten after 2 days. The Email page says why it waits.
- Drafts of replies are erased 30 days after their last change, like the text of the email.
- The answer goes on being written when you leave the chat, and you can read or write in another conversation meanwhile.

### Fixed

- A device stopped getting notifications some days after its session ended, without saying so.
- The first message of a new chat was lost if it could not be sent, and the draft of an email if the session ended while you were writing.
- A form in Settings that had been open for a while could bring back values that you had changed on another device.
- Spending was counted too low when a model took too long to answer: the provider may charge for it, so now the most it could cost is counted.
- An answer that took more than 5 minutes stopped being protected against starting another at the same time, and one that was left at once blocked the chat for a while.
- A reminder for the hour that is repeated when the clocks go back could be refused.

### Security

- The images that CIELITH is built on are fixed by their digest, and a robot proposes the new ones each month.

## [0.10.0] - 2026-12-26

Ready to be trusted with your data: it is copied every day, and each copy is restored to check that it works.

On a homelab with Portainer it installs itself, after saving a copy of the database, and a new `daily-backup` container starts. There are no migrations. Two things are optional, as variables of the stack:

- `POSTGRES_APP_PASSWORD`, a new password of 16 characters or more, so that the application cannot change its own audit log. Recommended.
- `CIELITH_BACKUPS`, a folder of the server on another disk, for the copies.

To restore a copy, follow [the guide](https://github.com/Ballenarcas/CIELITH/blob/main/docs/deployment/HOMELAB.md#copies). The apps for Windows and Android only change their version number.

### Added

- A copy of the database every day, restored in a separate database to check that it works. There are seven, one for each day of the week, and the bell tells you if one fails. `CIELITH_BACKUPS` keeps them in a folder of your server, better on another disk.
- Optional, with `POSTGRES_APP_PASSWORD`: the application uses a role of the database that can add to the audit log and never change it, and that cannot change tables.
- CI measures the memory and the speed of the server with years of invented data, and fails if a limit is passed.

## [0.9.1] - 2026-12-26

An app for Windows.

Download `cielith-setup.exe` below, run it and write the address of your server. Windows warns that the publisher is unknown, because the app is not signed: choose More info > Run anyway. If you installed CIELITH from the browser on that computer, uninstall it there, or you will have two.

On a homelab with Portainer the server updates itself. On your computer, pull and run `docker compose up --build -d`. There are no migrations.

### Added

- An app for Windows, to download from the release and install: its own window, an icon next to the clock, and starting with Windows if you want. Closing the window leaves it by the clock, where it keeps looking for notices every minute and shows them as Windows ones. Its pages come from your server, like the Android app.

## [0.9.0] - 2026-12-26

An app for Android.

Download `cielith.apk` below on your phone, let the browser install it, and write the address of your server. If you turned on notifications in Chrome on that phone, turn them off there first, or each one arrives twice.

On a homelab with Portainer the server updates itself. On your computer, pull and run `docker compose up --build -d`. There are no migrations.

### Added

- An app for Android, to download from the release and install: its own icon, notifications with the app closed that do not depend on the browser, and the microphone. The first time it asks for the address of your server. Its pages come from your server, so they update with it; only a change in the app itself needs installing it again.

### Fixed

- The voice was too quiet. It is now more than twice as loud, without distortion.

## [0.8.1] - 2026-12-26

Talking to it no longer means waiting in silence.

On a homelab with Portainer it installs itself, after saving a copy of the database. On your computer, pull, run `docker compose up --build -d` and then `docker compose exec backend alembic upgrade head`: there is one migration, `0032`, which only adds two columns.

### Added

- Choose in Settings the model that answers when you talk, apart from the one of the chat. A small one answers sooner.

### Changed

- Talking feels more like a conversation. What you say is turned into text while you are still in the pause that ends it, the pause is 0.9 seconds instead of 1.2, and when you talk the model thinks as little as it can. If it has to look something up, it says so first instead of leaving you in silence.
- The calendar is downloaded at most every 5 minutes instead of for each question, which took more than a second each time. A new event can take that long to appear.

### Fixed

- The voice left almost a second of silence between sentences and spoke slowly.

## [0.8.0] - 2026-12-26

Talk to it, and choose how it talks back.

On a homelab with Portainer it installs itself; the image is about 165 MB bigger because it brings the voice. On your computer, pull, run `docker compose up --build -d` and then `docker compose exec backend alembic upgrade head`: there are four migrations, from `0028` to `0031`, which only add columns and widen two. Voice needs `OPENAI_API_KEY`, to turn what you say into text, and the address with HTTPS; the rest works without them.

### Added

- Claude Opus 5.6 and Claude Sonnet 5.6, at the same price as the 5.5 ones, which stay. A new installation with Anthropic starts with Opus 5.6; the model you already chose does not change. Opus 5.6 needs an Anthropic account with the standard 30-day data retention.
- Dictation: a microphone in the chat writes what you say in the message box, and you read it before sending it. It is off until you turn on Voice in Settings, because the recording goes to OpenAI; it is not kept. It costs $0.0045 a minute, counts in your monthly budget, and a recording lasts 2 minutes at most.
- Talking without hands: you speak, a silence sends it, and the answer is read aloud by a voice that runs on your own server, so it is not sent anywhere. Speaking or touching the screen stops the voice. Because the microphone also hears other people, whatever it creates or changes waits for your approval on the screen, and nothing can be approved by voice. It ends by itself after a minute without speech and after 15 minutes. It is turned on together with dictation.
- Pronunciation: write in Settings how the voice says a word, such as a name. What you write in Japanese is said in Japanese.
- Personality: write in Settings how the assistant speaks in the chat, what it is called and what it calls you. It changes neither what it may do nor what waits for your approval, and email drafts are still written as you.
- Choosing how much GPT-6.2 Sol thinks: OpenAI now says which levels it has.

### Changed

- The model and its effort are chosen in one list next to the send button, with the price of each model, instead of two small menus under the title.

## [0.7.0] - 2026-12-25

An app that tells you things when it is closed, and what your day looks like.

On a homelab with Portainer it installs itself. On your computer, pull, run `docker compose up --build -d` and then `docker compose exec backend alembic upgrade head`: there are two migrations, `0026` and `0027`, which only add a table and two columns. Notifications with the app closed need a new variable, `PUSH_PRIVATE_KEY`; the rest works without it.

### Added

- Install CIELITH as an app on your computer and phone, from the address with HTTPS. Without a connection it opens and says so: no email, task, memory or conversation is stored on the device.
- Notifications with the app closed, on each device where you turn them on in Settings: a reminder is due, an email needs a reply or a change waits for your approval. They never say who wrote or what it says, and nothing can be approved from them. They need a new variable, `PUSH_PRIVATE_KEY`, and there is a database migration: see the [homelab guide](docs/deployment/HOMELAB.md#notifications-with-the-app-closed).
- Daily briefing: choose a time in Settings and the bell, and your devices if you turned notifications on, tell you how many tasks, reminders and new emails wait and which tasks are in progress. No model writes it, so it costs nothing. The home page adds what else today has: calendar, reminders and email to answer.
- Repeating calendar events appear on each of their dates, in the home page and for the assistant. Before, only the first one did.
- The Email page says when nothing has read your inbox for 15 minutes, instead of only showing an old date, and refreshes itself every minute.
- Ask the assistant what to do today: it looks at your tasks and their dates, what is in progress, your reminders, your calendar and the email to answer, and recommends a few things in order.

### Changed

- Made for wide 16:9 screens: pages use the whole width instead of a narrow column in the middle. Home and Tasks go in columns, an open email has the list next to it and the reply beside its text, and Settings has two columns. Phones keep one column.
- Open tasks are grouped: today, later and without a date.
- Today, in the home page and in Tasks, also shows the tasks in progress, whatever their date.
- Faster replies: saving a memory takes two calls to the model instead of three, and asking what to do today looks at tasks, reminders, calendar and email in one go. The log of the server says how long each reply took to show its first word.
- The assistant is told to look for more memories only when the answer needs them, because each search is one more call to the model and makes you wait.
- New interface icons, from the Solar Linear collection of SVG Repo.
- The logo and the icons of the app no longer carry a black background.
- The homelab guide covers a Tailscale container that restarts every few seconds and makes CIELITH slow.

### Security

- Vite 8.3.8 fixes a critical flaw of the development server (CVE-2026-140097). The production web server is nginx and was not affected.
- A reply of the assistant never loads images: the address of one could carry your data to another server. The production web server already blocked them.
- Checking an email address takes the same short time whatever is typed.

## [0.6.0] - 2026-12-25

Memory that brings what is related to your message.

On a homelab with Portainer it installs itself. On your computer, pull and run `docker compose up --build -d`. There are no migrations and no new variables in `.env`.

Finding memories by meaning, planned for this version, is left out until a measurement shows that it finds enough more than words alone.

### Changed

- The chat now receives the memories that share words with your message, not only the pinned ones. **A memory you had unpinned is no longer kept from the model**: it is sent when it is related. Delete the ones it should never see.
- What the assistant saves is no longer pinned, so it does not take room in every message. The memories you already have stay as they are.
- The assistant looks for memories by words instead of by exact text: "médico" finds "médicos".

## [0.5.2] - 2026-12-24

Choose how much the model thinks before it answers.

On a homelab with Portainer it installs itself. On your computer, back up the database, pull and run `docker compose up --build -d`, then `docker compose exec backend alembic upgrade head` and `docker compose restart worker mail`. Migration `0025` only adds a column. There are no new variables in `.env`.

### Added

- Choose how much the model thinks, next to its name in the chat. Each model shows only the levels it has, and "Default" works as before. More effort is slower and costs more, within the same monthly budget. Email keeps using the low one. Migration `0025` only adds a column.

### Changed

- The homelab guide covers what goes wrong most often: the wrong branch, a port already in use, a device without Tailscale and a private network that changed its name.

## [0.5.1] - 2026-12-24

Bring in the email you already had, and run CIELITH on your own server.

To upgrade, back up the database, pull and run `docker compose up --build -d`, then `docker compose exec backend alembic upgrade head` and `docker compose restart worker mail`. Migration `0024` only adds columns. There are no new variables in `.env`.

### Added

- Import older email: on the Email page, ask for the last 7 or 30 days of your inbox, up to 500 at a time. No model reads the ones more than 2 days old unless you ask for a draft, and your mailbox does not change. Migration `0024` only adds columns.
- Run CIELITH on your own server: a production stack for Portainer, with private HTTPS through Tailscale. Each version tag publishes its images and the server updates itself, after saving a copy of the database. See `docs/deployment/HOMELAB.md`.

### Fixed

- An email whose sender marks a whole HTML page as plain text is now shown as text, without its code.

## [0.5.0] - 2026-12-24

Cheaper conversations, a model of your choice to write email, and a simpler interface.

To upgrade, back up the database, pull and run `docker compose up --build -d`, then `docker compose exec backend alembic upgrade head`. Migrations `0022` and `0023` only add columns. There are no new variables in `.env`.

### Added

- A second model for email, chosen in Settings. It writes your drafts and looks once more at the emails the first model cannot sort, within the same daily limit. Until you choose one, nothing changes. Migration `0023` only adds columns.

### Changed

- A simpler interface: flat surfaces instead of glass and stars, lists without boxes, one main action per page and shorter texts. Settings folds away the details of prices and usage, an email shows the draft box only when there is a draft or you want to write one, and Copy and Save to memory appear when you point at a message. The search box (Ctrl K) opens every page. Integrations and Automations, which did nothing yet, are gone from the menu.
- OpenAI and Claude are called over HTTP, without their SDKs. The backend uses about 60 MB less memory, and a reply that never ends is cut at twice `AI_REQUEST_TIMEOUT_SECONDS`.
- The chat uses the provider's prompt cache, so the part of a conversation that was already sent costs much less while it lasts (5 minutes with Claude, 30 with OpenAI). Cached input is priced at its own rate, and the check before each reply assumes the highest one, so it can refuse slightly earlier when the budget is almost used up. Migration `0022` only adds columns.

### Fixed

- The pointer turns into a hand over everything that can be clicked.
- The chat now scrolls all the way down, so the "Latest" button no longer covers the buttons to approve or reject a change.
- OpenAI charges for caching by default, which the estimated cost did not count. Its real price is now used, and email calls turn caching off.

## [0.4.0] - 2026-12-22

Email: a model you choose sorts what arrives and drafts replies, and nothing leaves until you approve exactly what will be sent.

To upgrade, back up the database, pull and run `docker compose up --build -d`, then `docker compose exec backend alembic upgrade head`. Migrations `0016` to `0021` only add tables and columns. Email stays off until you set the new `MAIL_*` variables and `COMPOSE_PROFILES=mail` in `.env`; the steps are in [Development setup](docs/development/DEVELOPMENT_SETUP.md#email-optional).

### Added

- Reading one inbox over IMAP, off by default (`MAIL_*` and `COMPOSE_PROFILES=mail` in `.env`). The new `mail` service checks it every 5 minutes, never changes it and stores new email once, as plain text that is erased after 30 days. Migration `0016` only adds tables.
- A daily spending limit for work the assistant does on its own, €0.10 by default, apart from the monthly budget and inside it. Migration `0017` only adds columns.
- A model can sort new email and tell you in the bell when one needs a reply, after your quiet hours. It is off until you choose a model in Settings, which also says what is sent to its provider. The model has no tools and can only answer with a category, whether it is urgent and a summary. Migration `0018` only adds columns.
- An Email page with what arrived, as plain text: no images, links to click or files. The assistant can list email from the chat, with the sender, the subject and the summary but never the text, and any change it wants to make afterwards waits for your approval.
- Drafts: on the Email page, tell the model chosen for email what to answer and edit what it writes, or write it yourself. It sees only that email, your name and your instructions, never your tasks or memories. Migration `0019` only adds a table.
- Sending a reply over SMTP, off until you set `MAIL_SMTP_HOST`. You see the exact sender, recipient, subject and text and approve that; anything that changes afterwards needs a new approval. It only goes to the address of the email you answer, and warns you if that is not the sender's. Each approval is one attempt: if the outcome is unknown, it says so and never sends it again by itself. Migration `0020` adds a table and a column.
- Files in a reply: attach up to 15 MB from your computer. No model sees them, the approval covers their exact content, and they are deleted from the database once sent or after 30 days. Migration `0021` adds a table and a column.
- The demo has an invented inbox, and one of its emails tries to deceive the assistant. Email is sorted, drafted and approved as in the real one, but no mail server is contacted and nothing is sent.
- The prompt-injection suite also attacks with whole emails, from the mail server to the reply that leaves.

## [0.3.0] - 2026-12-22

The assistant asks before it does anything risky, and a log shows what it did and what you decided.

To upgrade, back up the database, pull and run `docker compose up --build -d`, then `docker compose exec backend alembic upgrade head`. Migrations `0014` and `0015` only add tables. There are no new variables in `.env`.

### Added

- An append-only audit log of the assistant's changes and of every undo, chained by hashes. `app.cli verify-audit` checks it. It keeps no message content.
- Risk tiers. The assistant can no longer delete anything by itself, and once it reads the calendar in a turn, every change it makes in that turn waits too. The request keeps the exact arguments, works once and expires after 15 minutes. Each request is a card in the chat with everything that would run, whether the calendar was read, and Approve and Reject.
- An Activity page with what the assistant did or asked to do, what you decided, and whether the audit log is intact.
- A prompt-injection suite in CI: a model that obeys every order hidden in a calendar event never deletes or changes anything without approval.
- The demo can ask to delete a task: `Delete task: book the dentist`. It also has an invented calendar, and one of its events tries to deceive the assistant: `What is on my calendar?`.

### Fixed

- The first visit to the assistant after creating an account could answer one request with an error 500.
- The Memory page said that the assistant never changes your memories. It can save and edit them, with undo.

## [0.2.0] - 2026-12-20

The first proactive part: things can happen without a message from you, and the app tells you.

To upgrade, back up the database, pull and run `docker compose up --build -d`, then `docker compose exec backend alembic upgrade head`. Migrations `0011` to `0013` only add tables and columns. There are no new variables in `.env`.

### Added

- Storage for events and background jobs. An event received twice is stored once.
- A `worker` service that runs background jobs. A job interrupted by a crash is done by the next worker, its changes are never applied twice, and one that keeps failing is given up after 5 attempts. `app.cli list-jobs` and `retry-job` handle those.
- Reminders from the chat: `Remind me in 20 minutes to call mum`. They can be listed, deleted and undone, and they arrive at their time even during quiet hours.
- A bell with the notices: due reminders and background jobs that were given up.
- Simulated events in the demo: one is waiting in the bell, and `app.cli simulate-event` sends more.
- Quiet hours, in Settings: background jobs that are not urgent wait for their end. The time zone can be changed there too; it was always Europe/Madrid.
- Claude Fable 5.2, Opus 5.5, Sonnet 5.5 and Haiku 5.5 can be selected.

### Changed

- OpenAI models updated: GPT-6.3 Astra replaces GPT-6 Astra, and GPT-6.2 Sol replaces GPT-6.1 Sol. Whoever had a replaced model selected must choose another one.

### Fixed

- Claude could not be used: its models were never verified and its adapter rejected every request with tools, which is every chat message.

## [0.1.0] - 2026-12-16

First tagged release.

### Added

- One-command demo with a simulated model and synthetic data: `docker compose -f docker-compose.demo.yml up --build`.
- The model can be switched from the chat; the list shows the price of each one.
- The assistant can read several calendars at once: separate their links with spaces in `CALENDAR_ICS_URL`.
- Architecture Decision Records in `docs/adr/`.
- Apache-2.0 license, contributing guide and security policy.

### Changed

- Updated ESLint to clear five advisories in development dependencies, one of them critical (`cross-spawn` on Windows).
- CI also runs on `develop` and `release/*`, pins its actions, requires 95% backend coverage, scans the whole history for secrets, audits dependencies and uses the demo end to end.
- The calendar tool reads any private iCal link. **Breaking:** rename the old calendar link and email variables in `.env` to `CALENDAR_ICS_URL` and `CALENDAR_ICS_USER_EMAIL`.

### Fixed

- Changes the assistant made within one clock tick could be listed out of order.
- Every `app.cli` command, including `create-user`, crashed inside the Docker image.

### Removed

- Projects and notes, from the API, the assistant and the interface. **Destructive:** migration `0010` deletes their data.
- Internal agent-workflow documents and the previous decision log, replaced by the ADRs.

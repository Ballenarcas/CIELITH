# Homelab with Portainer and Tailscale

How to run CIELITH on a private server that updates itself with each release. The reasons are in [ADR 0016](../adr/0016-homelab-deployment.md).

```mermaid
flowchart LR
    tag[Version tag] --> ci[GitHub: checks and images]
    ci --> branch[deploy branch]
    portainer[Portainer] -- looks every 5 minutes --> branch
    portainer --> stack[CIELITH]
    phone[Your devices] -- HTTPS, private network --> serve[Tailscale Serve] --> stack
```

The server only makes outgoing connections. Nothing is opened to the internet.

You need an Intel or AMD server with Docker, Portainer (the Community edition is enough) and Tailscale.

## 1. The first release

The `deploy` branch and the images appear with the first version tag after v0.5.0. GitHub may create the images as private. To let the server download them, open `cielith-backend` and `cielith-frontend` under Packages in your GitHub profile and, in Package settings, make both public. They contain the code of this repository and no secrets.

## 2. HTTPS with Tailscale

1. In the Tailscale admin console, under DNS, turn on MagicDNS and HTTPS certificates. The name of the machine will appear in a public list of certificates: choose one that says nothing private.
2. On the server, run `sudo tailscale serve --bg 8420`. It prints the address, such as `https://server.example.ts.net`. If Tailscale runs in a container, that container needs `network_mode: host`, and the command goes inside it: `sudo docker exec tailscale tailscale serve --bg 8420`.
3. Install Tailscale, with the same account, on each device you will use CIELITH from. Being on the same Wi-Fi is not enough: the address only works through Tailscale, and the port is open only inside the server.

Do not use `tailscale funnel`: it would publish CIELITH to the internet.

Once the stack of step 3 is running, you can install CIELITH as an app on each device. On Windows, download `cielith-setup.exe` from the [latest release](https://github.com/Ballenarcas/CIELITH/releases/latest) and write the address of step 2. Windows warns that the publisher is unknown, because the app is not signed: choose More info > Run anyway. On another computer, use the install button in the address bar of Chrome or Edge. On Android, download `cielith.apk` from the [latest release](https://github.com/Ballenarcas/CIELITH/releases/latest), let the browser install it and write the address of step 2. On iPhone and iPad, Safari > Share > Add to Home Screen, and sign in again there. It still needs Tailscale and the server: without them it only says that it cannot reach it.

## 3. The stack in Portainer

Stacks > Add stack > Repository:

| Field | Value |
|---|---|
| Name | `cielith` |
| Repository URL | `https://github.com/Ballenarcas/CIELITH` |
| Repository reference | `refs/heads/deploy`, not `main`: that one is for development |
| Compose path | `docker-compose.yml` |
| GitOps updates | On, polling, every `5m` |

Environment variables:

| Variable | Value |
|---|---|
| `POSTGRES_PASSWORD` | A new one, long and random. It cannot be changed here alone afterwards |
| `ALLOWED_ORIGINS` | The address of step 2, without a final `/` |
| `OPENAI_API_KEY`, `ANTHROPIC_API_KEY` | The ones you use |
| `PUSH_PRIVATE_KEY` | For notifications with the app closed: see [below](#notifications-with-the-app-closed) |
| `MAIL_REPLICAS` | `1` to read your email, with the `MAIL_` variables of [.env.example](../../.env.example) |

Some go together, and nothing starts with only a part of them: `MAIL_IMAP_HOST`, `MAIL_USERNAME`, `MAIL_PASSWORD` and `MAIL_USER_EMAIL` on one side, `CALENDAR_ICS_URL` and `CALENDAR_ICS_USER_EMAIL` on the other. The last one of each is the email of your account in CIELITH.

The rest of [.env.example](../../.env.example) works too, except `POSTGRES_DB`, `POSTGRES_USER`, `TRUSTED_PROXY_IPS`, `COMPOSE_PROFILES` and the ports. `CIELITH_PORT` (8420) and `CIELITH_SUBNET` (`172.30.77.0/24`) change the port and the internal network if something else uses them.

When it finishes, `database`, `backend`, `worker` and `frontend` are running, and `backup` and `migrate` have exited with code 0.

## 4. Your account

To start from nothing, open a console in the `backend` container and run `python -m app.cli create-user --email you@example.com --name You`.

To bring the data of another computer, both must run the same version:

1. There, stop the mail process, so only one of the two reads the mailbox, and save a copy:
   ```bash
   docker compose stop mail worker backend
   docker compose exec -T database sh -c 'pg_dump -Fc -U "$POSTGRES_USER" "$POSTGRES_DB"' > cielith.dump
   ```
   In PowerShell, use Git Bash for this: `>` damages the file.
2. Copy `cielith.dump` to the server. It contains all your data: delete it when you finish.
3. On the server, replace what the new stack has:
   ```bash
   docker stop cielith-backend-1 cielith-worker-1 cielith-mail-1
   docker exec -i cielith-database-1 pg_restore -U cielith -d cielith --clean --if-exists \
     --no-owner --no-privileges --single-transaction --exit-on-error < cielith.dump
   docker start cielith-backend-1 cielith-worker-1 cielith-mail-1
   ```

## Notifications with the app closed

They are optional and off until you do this:

1. Open a console in the `backend` container and run `python -m app.cli create-push-key`. Put what it prints in the stack as `PUSH_PRIVATE_KEY` and update the stack.
2. On each device, open CIELITH (on Android, the app), go to Settings > Notifications on this device and choose Turn on. On iPhone and iPad (iOS 16.4 or later), only the app added to the Home Screen offers it.
3. To try it, ask the assistant to remind you of something in two minutes and close the app.

They travel through the push service of the browser's maker (Google, Mozilla, Apple or Microsoft), so the server needs to reach the internet. The device gets them without Tailscale, but opening one needs it. Signing out turns them off on that device. If you change the key, turn them on again on each one.

The Windows app needs none of this. While it runs, also with its window closed, it asks the server every minute what waits, so it needs Tailscale. Right-click its icon next to the clock to turn notices off. If you do not use it for the time that ends a session (a day), it asks you to sign in again. If none appear, allow them in Settings > System > Notifications of Windows.

## Updates

Publishing a version tag is what updates the server: GitHub runs all the checks, publishes the images and moves the `deploy` branch. Portainer then downloads them, saves a copy of the database, applies the migrations and starts the new version. CIELITH is not available for some seconds.

**If it does not start after an update,** look at the log of the `migrate` and `backup` containers. A migration that fails changes nothing in the database.

**To go back to an earlier version:**

1. In Portainer, stop the stack and turn off GitOps updates.
2. Start only the database and restore the copy from before the update, as in step 4. The copies are in the `cielith_backups` volume, named by date.
3. Edit the stack to use the images of the earlier version: they are in the history of the `deploy` branch.

## If something fails

| What you see | What to do |
|---|---|
| There is no `backup` or `migrate`, or port 8000 is in use | The stack uses `main`. Remove it and its volumes, if they have no data yet, and create it from `refs/heads/deploy` |
| `address already in use` for port 8420 | Set `CIELITH_PORT` to a free one, such as `8400`, and run `tailscale serve --bg 8400` |
| `password authentication failed` in `backup` | `POSTGRES_PASSWORD` is not the one the database was created with |
| The address does not open on one device | Tailscale is not installed or not connected there |
| The address opens nowhere, with a certificate error | Compare it with `tailscale serve status`. If your private network changed its name, `serve` keeps the old one: `tailscale serve reset` removes every address of the server, then create them again |
| Everything works, but some clicks take many seconds | Look for `listen tcp 0.0.0.0:5252: bind: address already in use` in the log of the Tailscale container. Packages that also start its web panel, such as the one for CasaOS, can restart every 10 seconds because Tailscale already uses that port. In the Tailscale admin console, under Access controls, add `{"target": ["*"], "attr": ["disable-web-client"]}` to `nodeAttrs`: it only turns off Tailscale's own panel on your private network |
| Notifications do not arrive | Look in the log of `worker` for `push service`. If there is nothing, look at the notification settings of the phone or computer, and whether it saves battery for the browser |
| The page opens but you cannot sign in | `ALLOWED_ORIGINS` is not exactly the address in the browser |

## Copies

One is saved before each update and none is deleted: remove the old ones when you want. They are on the same disk as the database, so copy them somewhere else from time to time. Scheduled backups arrive in v0.10.0.

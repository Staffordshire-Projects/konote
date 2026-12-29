# Looking After KoNote

> **Audience:** The technical helper. The first two sections are also for the contact person at the agency.

KoNote backs itself up, installs Ubuntu's security updates and restarts parts that stop. You need to act on alerts, install new releases and practise a restore twice a year.

All commands here are typed on the server. Connect with `ssh ubuntu@` and the server's address.

## When an alert arrives

Alerts come by email from Healthchecks.io. They never contain participant information.

| Alert | What it means | What to do |
|-------|---------------|------------|
| **KoNote does not open** is down | Staff may not be able to use KoNote. Nothing has been deleted. | Agency: take notes on paper. Helper: open the site yourself. If it does not open, restart the server from the OVHcloud control panel, wait five minutes, then see [If KoNote does not open](#if-konote-does-not-open). |
| **KoNote backup or server problem** is down | There was no good backup in a day, or the last message in the email says what else is wrong: a full disk, a deletion that did not run, or a certificate that did not renew. | Helper: fix it the same day. Staff can keep working. |
| Either one is **up** again | It works again. | Nothing. |

## What runs by itself

| When | What |
|------|------|
| Every 5 minutes | Opens the login page as staff would, and reports that it worked |
| Every hour | Permanently deletes files whose deletion was approved, and checks the disk |
| 2 AM | Backs up both databases and sends encrypted copies to storage |
| 3:30 AM, when needed | Restarts the server after a security update |
| 9 AM | Checks that the certificate is being renewed |
| Sunday, 4 AM and 5 AM | Removes unused files, then restores the latest backup into a temporary place to test it |

Times follow the time zone you chose. Backups stay on the server for 30 days, and the activity log's backups for 90.

## Update KoNote

```bash
sudo /opt/konote/scripts/update-konote.sh
```

It backs up first and undoes the update by itself if KoNote does not open. See [Updating KoNote](update-and-rollback.md).

## Restore a backup

```bash
sudo /opt/konote/scripts/restore-backup.sh
```

It lists the backups, asks which one to use, and opens KoNote again. Everything entered after that backup disappears. If the backup is damaged, nothing changes.

Practise this twice a year on a spare server, not on the real one.

### If the server is lost

1. [Install KoNote](install-konote.md) on a new server, and point the web address at it. Skip the backup storage step for now. The new server makes a new recovery sheet.
2. On the new server, run `sudo nano /opt/konote/.env`. Replace `FIELD_ENCRYPTION_KEY` and `EMAIL_HASH_KEY` with the ones from the **old** sheet. Save with Ctrl+O, Enter, Ctrl+X.
3. Download the newest `main_...` and `audit_...` files from your storage container, and copy them into `/opt/konote/backups/` on the new server.
4. Run `sudo /opt/konote/scripts/restore-backup.sh`. When it asks for the backup key, paste the one from the **old** sheet.
5. Sign in with an old account and check that names are readable.
6. Run `sudo docker compose exec ops /usr/local/bin/ops-drop-replaced.sh` in `/opt/konote` to delete the empty databases that were replaced.
7. Run `sudo /opt/konote/scripts/setup-offsite-backup.sh` to start sending copies again.
8. Correct the new sheet: keep its **backup key**, and write in the old encryption key and email key. Keep the old sheet for 90 days, because it opens the older copies.

You lose at most one day of work.

## Set up alerts later

If you skipped alerts during setup:

1. Make an account at [healthchecks.io](https://healthchecks.io) and add both people under **Integrations**.
2. Add two checks:

   | Name | Period | Grace time | Setting |
   |------|--------|-----------|---------|
   | KoNote does not open | 5 minutes | 15 minutes | `SITE_CHECK_PING_URL` |
   | KoNote backup or server problem | 1 day | 2 hours | `HEALTHCHECK_PING_URL` |

3. Copy each check's ping address into `/opt/konote/.env`, for example `SITE_CHECK_PING_URL=https://hc-ping.com/...`
4. Run `cd /opt/konote && sudo docker compose up -d`.

## Let KoNote send email

KoNote works without email. With it, KoNote can send appointment reminders, and tell staff about deletion requests and exports. You need the details of an email service:

```ini
EMAIL_BACKEND=django.core.mail.backends.smtp.EmailBackend
EMAIL_HOST=smtp.example.ca
EMAIL_PORT=587
EMAIL_USE_TLS=True
EMAIL_HOST_USER=your-user
EMAIL_HOST_PASSWORD=your-password
DEFAULT_FROM_EMAIL=KoNote <noreply@youragency.ca>
OPS_ALERT_TO=helper@youragency.ca
```

Add them to `/opt/konote/.env`, then run `cd /opt/konote && sudo docker compose up -d`. Messages pass through that service, so check where it keeps them before you use it for a sensitive service.

To test it:

```bash
cd /opt/konote
sudo docker compose exec web python manage.py sendtestemail you@youragency.ca
```

## An administrator cannot sign in

Another administrator can set a new password under **Admin > Users**. If there is no other administrator:

```bash
cd /opt/konote
sudo docker compose exec web python manage.py changepassword USERNAME
```

## If KoNote does not open

```bash
cd /opt/konote
sudo docker compose ps                        # every line should say "Up"
sudo docker compose logs --tail 40 web        # why KoNote stopped
sudo docker compose logs --tail 40 caddy      # web address and certificate problems
sudo docker compose up -d                     # start whatever is not running
```

| What you see | Usual cause |
|--------------|-------------|
| `cannot be decrypted` | `FIELD_ENCRYPTION_KEY` in `.env` is not the key this data was saved with. Put the right one back. Do not enter anything until it is right. |
| `DisallowedHost`, or "400 Bad Request" | `ALLOWED_HOSTS` in `.env` must hold your web address and `localhost`, separated by a comma. |
| "CSRF verification failed" | `CSRF_TRUSTED_ORIGINS` must start with `https://`. |
| `challenge failed` | The web address does not lead to this server. |
| `No space left on device` | Run `sudo docker image prune -a`, then look at `sudo du -sh /opt/konote/backups`. |

After any change to `.env`, run `sudo docker compose up -d`. A plain restart does not read the changes.

Before you paste a log into an email, a public issue or an AI tool, remove anything about your agency or a person.

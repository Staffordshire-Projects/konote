# Installing KoNote

> **Audience:** The person setting up KoNote for an agency, and the agency's director.

> **KoNote is a pre-release.** Do not use it for real client information yet. It has not been through an outside security test. Try it with made-up people.

KoNote runs on one small rented server at OVHcloud, in Canada. Each agency has its own server, its own database and its own keys. Allow about an hour, plus waiting time for the server and the web address.

You type one command. The rest is a web page that asks a few questions.

## Before you start

| You need | Who arranges it | Notes |
|----------|-----------------|-------|
| An **OVHcloud account** in the agency's name | Agency | The agency should own the account and pay the bill, so it keeps control if the helper leaves. |
| A **web address**, such as `konote.youragency.ca` | Whoever manages the agency's website | If the service is sensitive, choose a name that does not say what it is. |
| A **password manager** that two people at the agency can open | Agency | It holds the keys. |
| **Two people** who get alerts by email | Agency | One is the helper. The other works at the agency. |

## 1. Order the server

On [OVHcloud's VPS page for Canada](https://www.ovhcloud.com/en-ca/vps/vps-canada/), choose:

| Choice | Pick |
|--------|------|
| Model | **VPS-1**, or anything with at least 4 GB of memory and 40 GB of disk |
| Location | **Beauharnois, Canada**. Do not choose a **Local Zone**: KoNote cannot run there. |
| System | **Ubuntu 24.04** |
| Options | **Automated daily backup**, if you can. It is a second safety net. |

Check that the order summary says Canada before you pay. OVHcloud then emails you the server's address (four numbers, such as `203.0.113.10`) and a password.

## 2. Point the web address at the server

Ask whoever manages the web address to add this record:

| Type | Name | Value |
|------|------|-------|
| A | `konote` (the part before your agency's name) | The server's four numbers |

If that name already has a CNAME or AAAA record, delete it. If the address is managed in Cloudflare, choose **DNS only**. The change can take from a few minutes to a few hours.

## 3. Type one command

Open **Terminal** on a Mac, or **PowerShell** on Windows, and connect with the server's four numbers:

```bash
ssh ubuntu@203.0.113.10
```

Answer `yes`, then type the password from the email. Nothing shows while you type. The first time, OVHcloud makes you choose a new password and then disconnects you. Connect again with the new one, and save it in the password manager.

Then paste these two lines:

```bash
curl -fsSLO https://raw.githubusercontent.com/Staffordshire-Projects/konote/main/scripts/install.sh
sudo bash install.sh
```

It asks for the web address, checks that it leads to this server, and gives you a private link. Open the link in your browser. You can close the terminal window.

## 4. Finish on the web page

| Step | What you do |
|------|-------------|
| Questions | Say whether the site is private or a demo that anyone can open, and choose the time zone. |
| Installing | Wait from 5 to 15 minutes. |
| Recovery sheet | Save three keys, then type part of them from your saved copy. |
| Account | Make your own administrator account. |
| Alerts | Make a free Healthchecks.io account and paste one key. A test alert is sent to you. |
| Copies | Say where to keep encrypted backup copies. See [Storage for backups](#storage-for-backups). |
| Done | Open KoNote and sign in. [Five questions](admin/getting-started.md) set it up for your agency. |

If something stops, run `sudo bash install.sh` again. It carries on from the same place and keeps the keys.

> **The keys are the one thing you must not lose.** KoNote locks names, birth dates and notes with the encryption key. If it is lost, nobody can bring that information back, including us. Keep the sheet in a password manager that two people can open, and a printed copy in a locked place. Never keep it in email or beside the backups.

## Storage for backups

KoNote makes a backup on the server every night. This keeps an encrypted copy in another Canadian city, in case the server is lost. The server can add copies, but it cannot read or delete them.

In the OVHcloud control panel, open **Public Cloud > Storage > Object Storage**.

1. **Users** tab: create a user for backups. Save its access key and secret key. The secret is shown once.
2. **Containers** tab: create a container in **Toronto** (or in Beauharnois, if your server is in Toronto). Turn **versioning** on, keep it private, and choose your own user as the owner, not the backup user.
3. **Users** tab, **...** beside the backup user, **Import a policy**. Save this as a file, with your container's name in it, and import it:

   ```json
   {
     "Statement": [{
       "Sid": "AddBackupsOnly",
       "Effect": "Allow",
       "Action": ["s3:PutObject"],
       "Resource": ["arn:aws:s3:::YOUR-CONTAINER/*"]
     }]
   }
   ```

4. Open the container's **Lifecycle** tab and create two rules, so old copies are deleted:

   | Prefix | Expire current versions after | Delete non-current versions after |
   |--------|------------------------------|-----------------------------------|
   | `main/` | 15 days | 15 days |
   | `audit/` | 60 days | 30 days |

   These match the 30 and 90 days that backups are kept on the server. KoNote tells people that deleted files leave the backups after 30 days, so do not make the `main/` total longer.

Then type the container's name and the two keys on the setup page. If you skipped that step, run this on the server instead:

```bash
sudo /opt/konote/scripts/setup-offsite-backup.sh
```

These steps follow OVHcloud's guides on [users and policies](https://docs.ovhcloud.com/en/guides/storage-and-backup/object-storage/s3-identity-and-access-management) and [lifecycle rules](https://docs.ovhcloud.com/en/guides/storage-and-backup/object-storage/s3-bucket-lifecycle), read in December 2026.

## Before you add real participants

- [ ] A test alert arrived for both people.
- [ ] Two files are in the storage container.
- [ ] Two people can open the recovery sheet.
- [ ] You practised [restoring a backup](looking-after-konote.md#restore-a-backup) once.
- [ ] The agency's privacy lead agreed. See [Privacy policy template](privacy-policy-template.md).

Next: [Looking after KoNote](looking-after-konote.md).

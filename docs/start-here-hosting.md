# Start Here: Hosting KoNote in Canada

> **Audience:** Nonprofit staff who want to set up KoNote. No technical background needed for this page.
> **Next step for your technical helper:** [Deploying KoNote on OVHcloud VPS](deploy-ovhcloud.md)

KoNote runs on **one rented server at OVHcloud, in a data centre in Canada**. This is the only hosting setup we document and support.

## Why OVHcloud in Canada

- **Your client data stays in Canada.** You choose a Canadian data centre when you order the server.
- **Low cost.** A small server costs about the same as a monthly phone plan. Check [OVHcloud's VPS Canada page](https://www.ovhcloud.com/en-ca/vps/vps-canada/) for current prices.
- **Simple.** Everything KoNote needs runs on that one server. KoNote takes its own daily backups, checks its own health, and restarts itself if something stops.

## What You Need Before You Start

| What | Why | Who usually does it |
|------|-----|---------------------|
| An **OVHcloud account** | To rent the server | You (the agency) |
| A **VPS** from OVHcloud, with **Canada** chosen as the location, running **Ubuntu** | This is where KoNote will run | You, or your helper |
| A **web address** you own (for example, `konote.youragency.ca`) | So staff can reach KoNote | You, or whoever manages your website |
| An **email address for alerts** | Tells you when backups stop, and once email is set up, what went wrong | You |
| A **password manager** (such as Bitwarden or 1Password) | To keep the encryption key safe | You |
| About **one hour** with a technical helper | To run the setup script | Your helper |

**When you order the server:** look for the location setting and choose **Canada**. Before you pay, check that the order summary says Canada.

## How Setup Works

1. **Order the server** at OVHcloud, in Canada.
2. **Point your web address** to the server. OVHcloud shows the server's address (IP address) in your account. Whoever manages your domain adds it there.
3. **Run the setup script.** Your helper runs one command from [the OVHcloud guide](deploy-ovhcloud.md#automated-path-recommended). It sets up the server, installs KoNote, turns on secure web access (https), and turns on daily backups.
4. **Save the encryption key.** The script prints it at the end. Save it in your password manager right away, and keep a printed copy in a locked place.
5. **Set up your agency.** Follow the [Agency Setup Guide](agency-setup-guide/) to add programs, staff and settings.

## The Encryption Key: The One Thing You Must Not Lose

KoNote locks client names, birth dates and notes with an encryption key. **If the key is lost, that information can never be recovered.** No one, including us, can get it back.

- Keep the key in a password manager that at least two trusted people can open.
- Keep a printed copy in a sealed envelope in a locked place.
- Never keep the key in the same place as your backups, in email, or in a shared drive.

See [Backup and Restore](backup-restore-runbook.md#4-encryption-key-management) for details.

## Staff Sign-In

Staff can sign in with a KoNote username and password. If your agency uses Microsoft 365, you can also turn on **Sign in with Microsoft** so staff use their work accounts. This does not change where KoNote is hosted. Your data still stays on your OVHcloud server in Canada.

## Getting Help

- **Technical setup steps:** [Deploying KoNote on OVHcloud VPS](deploy-ovhcloud.md)
- **Updating KoNote later:** [Update and Rollback Guide](update-and-rollback.md)
- **Backups and recovery:** [Backup and Restore Runbook](backup-restore-runbook.md)

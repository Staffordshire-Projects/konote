# Updating KoNote

> **Audience:** The technical helper who looks after an agency's server.

## Update

Connect to the server and run:

```bash
sudo /opt/konote/scripts/update-konote.sh
```

It moves KoNote to the newest numbered release. A release that starts with 0, such as `v0.9.0`, is a pre-release and not for real client information. The [release list](https://github.com/Staffordshire-Projects/konote/releases) says what changed in each one.

| Step | What happens | Is KoNote open? |
|------|--------------|-----------------|
| 1 | Finds the newest release and downloads it | Yes |
| 2 | Closes KoNote and backs up both databases | No |
| 3 | Starts the new version and checks that the login page opens | No |
| 4 | If it does not open, puts back the old version and the backup | No |

Tell staff before you start, and choose a quiet time. Steps 2 and 3 usually take a few minutes. Nothing that staff entered before you started is lost, even if the update fails.

Afterwards, sign in and look at one participant's file.

### Other ways to run it

| To do this | Run |
|------------|-----|
| See whether there is a newer release | `sudo /opt/konote/scripts/update-konote.sh --check` |
| Choose a release | `sudo /opt/konote/scripts/update-konote.sh v1.2.0` |
| Read what happened last time | `cat /var/log/konote-update.log` |

### If it says no

| Message | What to do |
|---------|------------|
| No numbered release has been published yet | Nothing. Wait for the first release. |
| This server runs a newer version | Nothing. An older release cannot read data that a newer one has changed. |
| The backup did not work | Read the reason it shows. KoNote is open as before. |
| Less than 3,000 MB of disk is free | Run `sudo docker image prune -a`, then try again. |
| A file on this server was changed by hand | Run `cd /opt/konote && sudo git status` to see which one. Keep a copy, then undo the change with `sudo git checkout -- FILENAME`. |

If an update was undone, [report the messages it showed](https://github.com/Staffordshire-Projects/konote/issues). They contain no keys, but read them first and remove anything about your agency. Stay on the old version until there is a newer release.

## Go back to an earlier day

An update that opened but turned out to be wrong is best fixed by the next release. If you cannot wait, restore the backup made just before the update together with the version it came from. Everything entered since then will be lost.

```bash
cd /opt/konote
sudo git checkout v1.1.0                      # the version you had before
sudo nano .env                                # set KONOTE_RELEASE and KONOTE_VERSION to v1.1.0
sudo ./scripts/restore-backup.sh
```

To restore a backup without changing the version, see [Restore a backup](looking-after-konote.md#restore-a-backup).

## Test and demo servers

A server that follows unreleased code uses `scripts/deploy.sh` instead. It makes no backup and does not undo a bad update, so do not use it where real participants are kept. See [Dev Server](deploy-dev-vps.md).

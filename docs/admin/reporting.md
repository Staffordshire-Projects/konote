# Reporting

How to set up report templates, configure demographic breakdowns, and manage export monitoring.

---

## Report Template Setup

Report templates let you customise how demographic breakdowns appear in reports.

**To create a report template:**

1. Click **Manage** -> **Report Templates**
2. Click **Upload CSV** -- download the sample CSV template first if needed
3. The CSV defines demographic dimensions: age bins, custom field categories, and merged categories
4. Preview the profile, then confirm to save
5. Link programs to the report template

When executives export reports, they can select a report template to use custom demographic breakdowns instead of the defaults.

**Small groups:** A count under 5 is shown as "< 5", and nothing else about that group is shown. One more group is marked "suppressed" so that nobody can work out the small count by subtraction. Confidential programs are never broken down.

**Who counts:**

- **People served:** anyone the program recorded a contact with, or marked present at a group session, in the period. Each person counts once. People who have since finished are included. An unanswered call does not count.
- **New people:** people who started in the program for the first time. Someone who left and came back is not new.
- **Results:** the average of people's first and latest scores in the period, for those with at least two. Results such as Job Placement show how many people reached them.
- A program is credited only with its own notes and groups. When a report covers several programs, the overall total counts each person once.

---

## Standard Codes

Some funders ask how your work fits a shared standard. You can match programs, metrics and goals to the code lists of the Common Impact Data Standard (CIDS), and the codes are then printed in your reports.

1. Click **Admin** -> **Standard Codes**. An administrator presses **Get the code lists** the first time. The server must be able to reach `codelist.commonapproach.org`.
2. Choose **Programs**, **Metrics** or **Goals**, and a code list.
3. Press **Suggest codes for this page**, or open **Choose a code yourself**.
4. Press **Approve** or **Dismiss**. Only approved codes are printed.

Only program managers see goals, and only those in their own programs. Reports show how many people have a goal with each code, never whose goal it is. Small numbers are hidden, and confidential programs' goals are left out. The lists are in English only.

What is sent to AI, if anything, is in the [AI Provider Guide](../ai-provider-guide.md).

---

## Weekly Export Summary Email

KoNote can email administrators a weekly digest of all data export activity. This helps with privacy oversight and funder compliance.

### What the Summary Includes

- Total number of exports in the period
- Breakdown by export type (program report, funder report, data extract, etc.)
- Count of elevated exports (exports flagged for extra monitoring)
- Download status (downloaded, pending, revoked)
- Top 5 staff members by export volume

### Running Manually

```bash
# Send the weekly summary email to admins
python manage.py send_export_summary

# Preview without sending
python manage.py send_export_summary --dry-run

# Use a custom lookback window (e.g., 14 days)
python manage.py send_export_summary --days 14
```

### Setting Up as a Scheduled Task

Run this command **once per week** (e.g., every Monday morning):

**Linux/Mac (cron):**

```bash
# Run every Monday at 8:00 AM
0 8 * * 1 cd /path/to/konote && python manage.py send_export_summary >> /var/log/konote-export-summary.log 2>&1
```

**Docker Compose:**

```bash
0 8 * * 1 docker compose -f /path/to/docker-compose.yml exec -T web python manage.py send_export_summary >> /var/log/konote-export-summary.log 2>&1
```

**OVHcloud VPS or other Linux host:** Use the cron method above (Linux/Mac cron).

### Who Receives the Email

- If `EXPORT_NOTIFICATION_EMAILS` is set in your environment variables, the summary goes to those addresses
- Otherwise, it goes to all active admin users who have an email address on file

The command is **stateless and idempotent** -- running it multiple times in the same week sends duplicate emails, but causes no data changes. If no exports occurred in the period, the email still sends (showing zero counts).

---

## What's New in Reporting

KoNote now automatically tracks additional data about service episodes and goals. This happens in the background — staff don't enter anything new — but it makes reports significantly more detailed.

### Episode-Based Statistics

Every progress note is now automatically linked to the participant's service episode (their enrolment in a program). This means reports can answer questions like:

| Report Question | What It Tells You |
|---|---|
| **Service hours per episode** | Total hours of service delivered to each participant in a program |
| **Number of contacts per episode** | How many sessions, calls, or other interactions per participant |
| **Service intensity** | Average hours or contacts for participants who completed vs. those who withdrew |
| **New vs. returning participants** | How many participants are first-time intakes vs. re-enrolments |
| **Completion rate** | Percentage of participants who completed the program or met their goals |

These statistics were previously impossible to calculate because notes weren't connected to episodes. They now update automatically as staff write notes.

### Goal Source Tracking

KoNote now classifies who initiated each goal:

| Classification | How It's Determined |
|---|---|
| **Jointly developed** | Both the worker's description and the participant's own words are recorded |
| **Participant-initiated** | The participant's own words are recorded but no worker description |
| **Worker-initiated** | Only the worker's description is recorded |
| **Funder-required** | Classified by the system based on program metric templates |

This classification is automatic — it reads what staff already enter and categorises it. No new fields or forms.

**Why it matters:** Funders increasingly ask whether goals are participant-driven. Reports can now show "72% of goals were jointly developed with participants" — a quality metric that demonstrates person-centred practice.

### Goal Timeline Tracking

If you set a **default review period** for a program, every new goal in that program automatically gets a target date.

**To set this:**
1. Go to **Manage** > **Programs**
2. Edit the program
3. Set **Default goal review days** (e.g., 90 for a 3-month review cycle)

Reports can then answer: "Were goals achieved on time?" and "What's the average time to goal achievement?"

### On-Hold Goals

Goals can now be paused ("on hold") when a participant is in crisis or temporarily unavailable. On-hold goals:

- Still appear in the participant's plan (they're not deleted or deactivated)
- Still count toward active goal statistics
- Do **not** prompt for metric entry during progress notes (since the participant isn't actively working on them)
- Can be resumed at any time

This gives more accurate reporting — paused goals aren't counted as failures or dropouts.

---

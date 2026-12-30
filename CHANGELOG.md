# Changelog

All notable changes to KoNote are documented here. This log is written for agency staff and administrators — not developers. For technical details, see `docs/technical-documentation.md`.

The format follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/).

---

## [Unreleased]

### Added

**AI features are back, with participant text off until you turn it on**
- **Goal drafts:** staff write what the participant said, and AI drafts a measurable goal with metrics. **Feedback summaries:** Outcome Insights can draft a summary for reports. **Ask a Question:** managers can ask about participant suggestions. **Metric rationales:** a note, in English and French, on why a metric is worth tracking.
- The first three send what participants said to an AI service. They stay off until an administrator turns on "AI on Participant Text" and a service is set in `INSIGHTS_API_BASE`. Demo mode no longer turns it on.
- Participant text goes only to that service. Before, KoNote used OpenRouter without a warning if the setting was missing, and Docker never passed the setting on. The Features page now shows where text goes.
- KoNote removes known names and number patterns first, now also from goal and plan section names. **Other details that could identify someone can remain**, and the screens and guides now say so.
- Each use is in the audit log, without the text. Summaries are not saved.
- **If you used an earlier version:** check both AI switches on the Features page. If `OPENROUTER_API_KEY` is still in your `.env` file, metric rationales start working again.
- Not brought back: the Goal Builder chat and four other tools that no page linked to.

**Matching to standard codes (CIDS) is back**
- **Admin → Standard Codes** (or the Manage menu) matches programs, metrics and goals to six code lists of the Common Impact Data Standard, such as the UN Sustainable Development Goals and IRIS+. An administrator first presses **Get the code lists**.
- KoNote can suggest codes. Nothing counts until a person approves it, and you can choose a code yourself.
- Only program managers see goals here, and only those in their own programs. Administrators match programs and metrics.
- For programs and metrics, suggestions use AI if "AI Tools" is on. For goals they use AI only if "AI on Participant Text" is on, because goals hold the person's own words. Otherwise KoNote matches words on your own server and sends nothing.
- Approved codes are printed in the Standard Report and Build a Report. Goals are shown only as a number of people, with small numbers hidden.
- Not brought back: the CIDS data file export, the coverage dashboard and the evaluation framework editor.

---

## [0.9.0] — 2026-12-29 (pre-release)

The first numbered version. It is a pre-release, and so is every version that starts with 0. The higher numbers further down this page were used during development only, and nothing was published under them.

**Do not use KoNote for real client information yet.** It has not been through an outside security test. Use it to try the installation and KoNote itself with made-up people. The setup page says so too.

### Fixed

**Who sees what**
- Search, group rosters, the "Add Member" list, the note form, the participant PDF, quotes in Outcome Insights and the Sessions by Participant report now show only participants and programs the worker already has access to.
- Goals, plan sections, notes, events, meetings and alerts can be opened or changed only by staff who work in the program they belong to. Sharing a participant with that program is no longer enough.
- Participant charts, counts, insights and exports, and program reports, include only the programs concerned.
- The transfer page no longer names programs the worker does not belong to.
- New plan sections, goals, notes, events and alerts are filed under the program the worker is using at the time.
- A message left for "any worker" reaches only one program's team. Front desk staff who serve several programs choose the team.
- A worker blocked from a participant no longer sees that person in lists, search, the home page, messages, meetings, groups or approvals.
- The "Related note" list is gone from the event form. Links made earlier are kept.
- Program managers can now block a worker from a participant's file, for a conflict of interest, a personal relationship or a safety concern. Open the file, then **Info → Blocked workers**. Administrators can do it by record ID under **Admin → Blocked workers**. Nobody can lift a block on themselves, and the history is kept.
- Blocks now also cover the duplicate check, merging, deletion requests, survey answers, registration forms, the Sessions by Participant report, the program activity log, and files prepared before the block. Merging two files keeps the blocks from both.

**Deleting a participant's file**
- Approved deletions now happen. The server deletes the file 24 hours after the last approval; until then it can be cancelled. A deletion that has not run is marked overdue.
- Deletion covers registration forms, group and circle memberships, merged duplicates and waiting exports as well as the file itself.
- There is one option, permanent deletion. The two options that kept an "anonymised" file are gone, because goals and notes could still identify the person. Requests already made with those options must be cancelled and made again.
- A file cannot be deleted before its retention date. A file with no date can be, once the manager has checked the agency's policy.
- A new Former Participants list lets managers delete the files of people who have left all their programs.
- Only the managers involved see whose file a request is about.
- An administrator can approve when the person asking is the only manager, or the only one who is not blocked from the file.
- On a server with several agencies, approved deletions, old note drafts and expired export files are now cleared for every agency. Before, only the main one was covered.

**Server log**
- The server log no longer records what staff type in a search. Each line keeps the page, time and result.

**A person's whole file**
- "Export All Data" now holds everything KoNote keeps about a person in the manager's programs. New in the file: phone, email, alerts, contact log, messages, survey answers, registration forms, groups and attendance, circles, consent history, goals in the person's words, action steps, reflections, and cancelled notes marked as cancelled.
- The PDF, the spreadsheet and the data file hold the same records. The first page says which programs are covered and what is not in the file.
- The data file has a new layout (version 2.0): one list for each kind of record.
- The access request page has a shorter checklist that starts with this export.

**Everyday work**
- The Pending Submissions page opens again after a registration form has been linked to a participant.
- When a new program has a name such as "Counselling", the form again suggests making it confidential.
- Groups can be created and edited again.
- The progress, working-relationship and engagement choices appear again in detailed notes, and "No change" is saved.
- A goal in a detailed note can be opened with the keyboard.

**Encryption and the audit log**
- All intake answers, message subjects, meeting locations, portal display names, group members' names and typed reasons and review notes are now encrypted, like names and notes. The update encrypts what is already stored.
- **Back up before this update.** Text typed earlier stays readable in older backups until they expire, and in audit log entries already written.
- The audit log records every page or report that shows a participant, not only the participant's own page. Administrators can filter it by record ID to see who has seen a file.
- Typed reasons are no longer copied into the audit log.
- Changing the encryption key now covers every encrypted field. Some were missed before. It also works on a server with several agencies, where it could stop with an error.
- The program audit log shows participant page views again.

**Exports for outside evaluators removed**
- The Evaluator Export and the small-population export are gone, with their access pages and approval steps. Even without names, files with one row per person can identify people in small programs. Funder reports, charts and the export of one participant's own file stay.
- Records of past exports and who was given access stay in the database.

**Everyday work**
- A follow-up reminder stays on the home page until the worker presses "Done". Before, writing any other note removed it.
- A saved group session can be corrected or deleted. The activity log keeps the earlier attendance.
- KoNote refuses future dates for notes and group sessions, and asks before saving a second session for the same group on the same day.
- In a detailed note, ticking a goal opens it fully. The whole form works from the keyboard.
- The session date in a detailed note is filled in with today's date.
- The home page lists people with "No Recent Contact". It counts group attendance as contact, and shows the full number, not only the first ten.
- Charts and dates in the participant portal follow the day of the session, not the day the note was typed.
- About 430 French messages that appeared twice in a row now appear once.
- The `--client-id` option of `export_agency_data` is gone. For one person's file, use "Export All Data" on their page.

**Reports that count people**
- "People served" counts each person once, however many notes they have. It includes group attendance and people who have since finished. Someone in two programs is counted once in the overall total.
- Reports now show group sessions, attendances and average attendance. Build a Report works without choosing any measures, so attendance-only programs can use it.
- Someone who left and came back is no longer counted as new.
- Results show the average first and latest score. On measures such as PHQ-9 and GAD-7, a fall is shown as better. Outcome Insights no longer labels the lowest scores on these measures as "more support needed".
- Job Placement, Housing Secured and other results answered in words now appear in reports.
- When a count is under five, everything about that group is hidden, and one more group is hidden with it. Lowest and highest scores are gone.
- Reports cover fixed periods: a fiscal or calendar year, a quarter, or the periods a template sets.
- Confidential programs are never broken down by age, gender or anything else.
- Each report explains what its figures mean, and says that results do not show that the program caused the change.
- The dashboard counts group attendance as contact.
- Reports in French no longer mix in English.

**A setup page instead of a long guide**
- To install KoNote on a new Ubuntu server, type one command and finish in the browser. The page installs KoNote, makes the keys, checks that you saved them, makes the first account, sends a test alert, and sends the first backup copy.
- An outside service now tells two people when the login page stops opening, a backup fails, the disk fills up or the certificate does not renew.
- Security updates that need a restart now restart the server at night.
- New installations use the restricted account for the activity log, so KoNote itself cannot change or delete entries.
- Two short guides, Installing KoNote and Looking After KoNote, replace the long ones. The older installer script is gone.

**Settings that had no effect**
- These optional settings in the `.env` file never reached KoNote on a Docker server, and now do: outside proxy addresses, the Django admin switch, how long export links last, the wait before large exports, who is told about them, text messages (Twilio), and separate staff and portal addresses. **Check your `.env` file before you update:** a value typed there earlier now takes effect.

**One command to update**
- `sudo /opt/konote/scripts/update-konote.sh` moves a server to the newest numbered release. It backs up first and checks that the login page opens. If it does not, the old version and the backup are put back without help.
- Numbered releases are built and published on GitHub, so servers no longer follow unreleased code.

**Add a whole group at once**
- On a group's page, "Paste a List of Names" adds up to 200 people from a spreadsheet or a typed list, with birth dates if you have them. A check page shows what will happen first. People already on file are reused, so pasting the same list twice does no harm.

**Five questions instead of a wizard**
- A new KoNote starts with five questions and one of three starter kits: youth sports and recreation, confidential counselling, or family and community services. The kit sets the words, pages, forms and measures, in English and French.
- The setup wizard is gone. Running it a second time could lower privacy protection without saying so. The start page works once; change things later in Settings.
- The administrator chooses whether to work in the programs, and gets the right role at once.
- In new agencies, programs do not see each other's work until sharing is turned on. **Agencies already set up** keep their setting.
- The `apply_setup` command refuses a file that contains a name KoNote does not know, instead of reporting success.

**Safer starting settings**
- In a new agency, the front desk sees contact details only. The reason someone came, pronouns, health, custody and consent answers start hidden. **Agencies already set up:** updating does not change your settings, so check the Field Access page.
- Lowering the access level now lists the protections that will stop and saves nothing until the administrator confirms. The change is recorded.
- One person's sign-in mistakes no longer lock out everyone in the office. Five wrong passwords lock that account at that location for 15 minutes.
- New sites no longer start with a Google Drive link.
- Saving the settings page no longer turns the agency's colour black. The date format setting is gone, because nothing used it.

**Writing emails and the draft report template removed**
- Staff no longer write emails to participants inside KoNote. They use the agency's own email and log the contact. Appointment reminders by email and text stay.
- The draft "Program Outcome Report Template" is gone. The Standard Report covers the same content for the reports each funder needs. Old bookmarks lead to it.

**Survey automation and scoring removed, survey access corrected**
- Surveys no longer assign themselves, add up scores, or show and hide sections. Staff assign each survey. For a scored tool, record an assessment on the participant's file. A section that used to appear only after a certain answer now always appears: check the required questions in it.
- Surveys on a participant's file follow the same rules as notes: front desk staff and executives cannot open them, and only the participant's own staff can dismiss one.
- Answers now show in words. A choice used to show as its number.
- The form for entering a survey for a participant starts empty, keeps its answers after an error, and shows rating scales that have only a lowest and highest value.
- What was entered stays in the database.

**Portal journal, messages, resources and usage page removed**
- The participant portal keeps goals, progress, milestones, surveys and requests for a correction. The private journal, messages to a worker, "discuss next time", "my words", resource links and the usage page are gone, with their three feature switches.
- Messages were taken out because an agency has to watch them every day, and a person in distress could write to a channel nobody reads.
- The sign-up and consent pages now describe only what is there.
- What was entered stays in the database.

**Smaller features removed**
- Settings: the configuration file generator, chart diagnostics, the plausibility tuning page, backup reminders (the server makes the backups) and seven feature switches. Three of those switches never did anything: Shift Summaries, Participant Avatars and Plan Export to Word.
- Participant page: there is one layout, and the financial snapshot is gone. The fields it showed are still on the page.
- Groups: the project type, with its milestones and outcomes, and the relationship column. Existing projects work as ordinary groups. Attendance is in the menu whenever groups are switched on.
- Every new group must belong to a program. Without one, nobody could open it.
- Reports: schedules and deadline reminders. Use a calendar, and delete any scheduled `check_report_deadlines` job.
- The demo accounts and demo data pages now exist only on demonstration sites.
- What was entered stays in the database.

**Sector-standard codes, evaluation frameworks, multi-agency dashboard and offline collection removed**
- The Common Impact Data Standard (CIDS) export, dashboard and code review, the evaluation framework editor, the multi-agency dashboard and the ODK offline collection link are gone. KoNote's funder reports do not need them, and approving a report never sends anything to another agency.
- The metric and program forms are shorter, because the code fields are gone. The Organization Profile page keeps the name, mission and address.
- Codes, frameworks and settings already entered stay in the database. `ODK_CENTRAL_URL` and the other `ODK_...` settings do nothing now, and scheduled `sync_odk` or `aggregate_consortium` jobs should be deleted.

**AI features removed**
- KoNote no longer has AI features: goal drafting, metric and wording suggestions, the "Ask a Question" box and report summaries. Nothing is sent to an AI service.
- `OPENROUTER_API_KEY` and the `INSIGHTS_...` settings do nothing now. You can delete them from `.env`.
- The notes log on each metric is no longer shown. Its contents stay in the database.

**Security and privacy statements**
- The documentation and the in-app privacy page now say exactly what is and is not encrypted, what is logged, and that the encryption key is on the server. They no longer describe "Standard" and "Enhanced" protection, because no setting keeps the key away from the server.
- **If you copied our privacy policy template or privacy assessment answers, compare them with the new versions.**

**Unsaved notes**
- What a worker types in a note is kept as a draft in KoNote, encrypted and visible only to them. Before, it stayed in the browser, where the next person at the computer could find it. Drafts that earlier versions left in a browser are deleted when KoNote is next opened there.
- A note is no longer lost when the sign-in runs out or the connection drops. The page says what happened and keeps the text. Unfinished notes are listed on the home page for 7 days.
- The quick note page can save calls, texts and emails again. It now asks for their outcome; before, it refused to save and did not say why.
- Typing now counts as activity, so KoNote does not sign out someone who is still writing. Work in one tab keeps the others signed in.

**Backups**
- A failed or damaged backup now raises an alarm. Before, some failures were silent. The setup script asks for a free outside alarm address, so you are also told when the whole server is down.
- Every backup can be copied to separate Canadian storage, encrypted with a key that is not on the server. Run `scripts/setup-offsite-backup.sh`. The health report says if this is not set up.
- One script puts a backup back: `scripts/restore-backup.sh`. The guides had three sets of steps that did not agree.
- The weekly test restore now checks both databases and compares the number of records in every table.
- "2 AM" now means Eastern time. It was universal time. Set `KONOTE_TIMEZONE` in `.env` to change it.

**Changing the encryption key**
- Staff can keep working while the key is changed. The steps have changed: list both keys and restart first. See Security Operations.
- Saving a record that shows "[DECRYPTION ERROR]" no longer replaces the real text.
- A few unreadable values no longer stop KoNote from starting. A wrong key still does.
- The advice to change the key every 90 days is gone.

**Installer**
- The setup script asks whether this is a demo site or a live site. A live site has no demo login. Sites already installed keep their setting; to turn the demo login off, set `DEMO_MODE=false` in `.env` and restart.
- Running the setup script again keeps the existing encryption key and no longer creates or shows a new one.
- The script stops with a clear message if KoNote does not start or the administrator account cannot be created.

### Changed

**Cross-program note sharing explained correctly**
- The setting affects only staff who work in more than one program: on, they see those programs' notes together; off, one program at a time. It never opens a program's notes to other staff.

**"Metric Alerts" is now "Safety Alerts"**
- The old description promised automatic warnings from scores. KoNote has never done that: staff write these alerts themselves.

**Demographics collapsed by default**
- Sensitive demographic fields (gender identity, racial identity, LGBTQ+ status, Indigenous identity) are now collapsed behind a disclosure toggle on the participant Info tab. Staff can expand with one click when needed, but the data is no longer displayed every time a file is opened.
- This is a clinical best-practice change — demographic data collected for equity reporting should not be surfaced during routine service interactions.
- Admins can control which field groups are collapsed via Custom Fields settings (Admin → Custom Fields → Edit Group → "Collapsed by default" checkbox).
- **Recommendation for agencies:** Consider moving Disability and Caregiver Status into a separate "Service Accommodations" group that stays open, since these fields are relevant to daily service delivery. This can be done in Admin → Custom Fields without any code changes.

---

## Development version 2.2.0 — 2026-02-18 (never published)

### Added

**Suggestion tracking & Outcome Insights**
- Capture participant suggestions and reflections in every progress note
- Theme and linking system for categorising recurring feedback across participants
- Two-tier automation: keyword-based auto-linking on note creation, plus AI-generated themes during Outcome Insights analysis
- Responsiveness tracking with status workflow (open → in progress → addressed)
- Theme management at /manage/suggestions/ for program managers
- Executive dashboard shows top suggestion themes per program
- Contextual toast notification on note save when new suggestions are linked to themes

**Goal Builder**
- Combined goal creation form with section assignment, target naming, and three-tier universal metrics (Confidence, Progress, Wellbeing)
- Metric autocomplete from the library

**PM self-service administration**
- Program managers can manage plan templates, note templates, event types, metrics, registration links, and suggestion themes under /manage/
- No system admin access needed for programme-level configuration

**Staff messaging**
- Staff-to-staff messages about participants with My Messages dashboard
- Unread badge in navigation
- Front desk can leave messages; staff and program managers read messages for their programs

**Client transfer workflow**
- Move participants between programs with a dedicated transfer form
- Permission key (`client.transfer`) with role-based access
- Cross-program consent tracking and full audit trail
- Confidential program enrolments are preserved during transfer

**Portal staff management**
- Invite participants to the portal, manage and revoke access, reset MFA — all from the client detail page

**Automated scheduling**
- `send_reminders` management command sends SMS/email reminders for meetings in the next 36 hours, with automatic retry for failures
- `send_export_summary` management command emails admins a weekly digest of all export activity for privacy oversight

**System health monitoring**
- Staff-visible warning banners (yellow/red) on the Meetings page when SMS or email delivery is failing
- Admin alert emails after 24 hours of sustained delivery failures

**Onboarding interview guide**
- Session split into Discovery and Decisions sessions
- Privacy prerequisites document for agencies to complete before configuration
- Between-sessions homework with terminology and role alignment exercises

**First-run setup wizard**
- 8-step guided configuration UI for new instances
- `apply_setup` management command to configure an instance from a YAML/JSON configuration file

### Changed

- **URL restructuring** — PM-accessible management pages moved from /admin/ to /manage/ (plan templates, note templates, event types, metrics, users, audit logs, suggestions, registration). Old /admin/ URLs redirect permanently.
- **Client URL prefix** — Changed from /clients/ to /participants/ throughout the application, with redirects from old URLs
- **Executive dashboard redesigned** — Batch queries replace per-program loops; suggestion theme counts and top themes displayed per program
- **Actions menu consolidated** — Edit, Transfer, and all client actions merged into a single dropdown
- **Tab renames** — "Timeline" renamed to "History"; "Note" renamed to "Notes"
- **Template-driven chart interpretations** — Progress charts now include AI-generated narrative summaries when configured

### Fixed

- Mobile touch targets now meet 44px WCAG 2.2 AA minimum with explicit padding on nav, breadcrumbs, tabs, buttons, and selects
- Dark mode contrast on breadcrumbs, filter bars, add-link elements, and executive dashboard cards
- French translation improvements: explicit preferred_language for test users, translated programme names, metric names in analysis view
- Program manager privilege escalation via user edit form blocked
- HTMX cache bugs resolved with Vary: HX-Request middleware
- Heading level accessibility (h1→h3 skip corrected)
- Disabled buttons now use aria-disabled, tabindex, and aria-describedby for screen reader compatibility
- Back-button cache handling for plan editing pages
- Blue border/outline around main page content removed

---

## Development version 2.1.0 — 2026-02-13 (never published)

### Added

**Messaging & communications**
- Log phone calls, emails, SMS, and in-person contacts on the client timeline
- Quick-log buttons for common interactions (phone call, email, in-person visit)
- Full communication form for detailed logging with notes and follow-up flags

**Meeting scheduling**
- Schedule meetings with clients and track status (scheduled, completed, cancelled, no-show)
- Send SMS or email reminders when messaging is configured and the client has consented

**Calendar feed (iCal)**
- Subscribe to your KoNote meetings in Outlook, Google Calendar, or Apple Calendar
- Privacy-safe summaries show initials and record ID only — no client names in external calendars

**Consent management**
- CASL-compliant consent tracking for SMS and email on each client record
- Express and implied consent types with date tracking
- Consent withdrawal tracking and signed, time-limited unsubscribe links for clients

**Alert safety workflow**
- Two-person rule for alert cancellation: staff recommend cancellation with an assessment, program managers review and approve or reject

**Funder profiles & reporting**
- Upload demographic breakdown definitions as CSV
- Generate funder reports with custom age bins, merged categories, and small-cell suppression to protect participant privacy

**Permission matrix enforcement**
- 48 permission keys across 4 roles (receptionist, staff, program manager, executive)
- Enforced consistently across all views by decorators and middleware

**Scoped audit logs**
- Program managers see only audit entries for their own programmes
- Executives and admins see all entries

**Messaging health monitoring**
- Staff see warning banners if SMS or email delivery is failing
- Admins receive email alerts after repeated delivery failures

**Demo & testing support**
- `DEMO_EMAIL_BASE` environment variable routes demo user emails to tagged addresses for safe testing

**UX improvements**
- HTMX loading indicators with `aria-live` announcements for screen readers
- Form error summary with focus management and `role="alert"`
- Role-aware 403 ("access denied") page that explains what happened and what to do
- Touch targets meet 24x24px minimum for mobile and tablet use
- Success toast announcements for screen readers on form submissions

### Changed

- **Events tab redesigned** — now shows communications, meetings, alerts, and events on a unified timeline with filtering controls
- **Meeting permission keys** — meeting views now use `meeting.create` and `meeting.edit` instead of `event.create`, fixing a bug where program managers could not schedule meetings
- **Client detail page** — added consent indicators, contact information, and communication history sections

### Fixed

- Form error summaries now have `role="alert"` and auto-focus for screen readers
- HTMX search results announce updates to screen readers via `aria-live`
- Dark mode contrast on filter bar summary
- Heading level skip (h1 to h3) on Events tab corrected
- French translation coverage — 26 new strings extracted and translated
- Executive test user programme assignments in demo seed data

---

## Development version 2.0.0 — 2026-02-05 (never published)

### Added

**French language support**
- Full bilingual interface with over 2,100 translated strings
- Language switcher in the header following Canada.ca convention
- Cookie-based language persistence across sessions

**Client data erasure**
- Multi-PM approval workflow for PIPEDA/GDPR right-to-erasure requests
- Three erasure tiers: anonymise, purge, and delete
- Requires approval from all relevant program managers before execution
- Audit-logged with record counts only — no personal data in logs
- PDF receipts for completed erasure requests

**Self-service registration**
- Public registration forms with capacity limits and deadline dates
- Duplicate detection to prevent accidental re-enrolment
- Auto-approve option for streamlined intake

**Export hardening**
- CSV injection protection on all exports
- Elevated export monitoring and audit logging
- Secure, time-limited download links

**Confidential programmes**
- Sensitive programme isolation with separate audit logging
- Cross-programme duplicate detection that respects confidentiality boundaries
- DV-ready documentation and guided setup

**Demo mode**
- Safe evaluation environment with 5 demo users (one per role) and sample clients
- Demo data is invisible to real staff accounts

**Canadian localisation**
- Postal code format validation (A1A 1A1)
- Canadian phone number formatting
- Province/territory dropdowns
- Date and currency formatting by locale

**Outcome Insights**
- Programme-level and client-level progress trends
- Engagement pattern analysis
- Participant quotes with categorised feedback

**Metric library**
- Built-in outcome metrics for common programme areas
- CSV import/export for bulk metric management

**Custom client fields**
- Configurable field groups with text, number, date, dropdown, and checkbox types
- Admin interface for creating and organising fields

**Plan templates**
- Reusable outcome plan structures with sections, targets, and metrics

**Progress note templates**
- Configurable note types: standard session, brief check-in, crisis intervention, and more

**Invite links**
- Single-use registration links with pre-assigned roles and programme access

**AI integration (optional)**
- Metric suggestions and outcome improvement ideas via OpenRouter API
- All personally identifiable information scrubbed before any AI request

**PDF reports**
- Client progress reports via WeasyPrint (optional dependency)

**Groups & projects**
- Session logs, attendance tracking, highlights, milestones, and outcomes
- Group-level outcome reporting

**Duplicate detection & merge**
- Phone number and name/date-of-birth matching
- Cross-programme deduplication
- Admin merge tool with full data transfer between records

### Security

- Fernet (AES) encryption for all personally identifiable information fields
- Separate audit database with INSERT-only access
- Argon2 password hashing
- Azure AD single sign-on support
- Role-based access control with programme-scoped permissions
- CSRF, HSTS, Content Security Policy, and secure cookie configuration
- Programme-scoped access and field-level visibility controls
- ClientAccessBlock for cross-programme consent boundaries

### Changed

- Reporting redesigned with funder-specific profiles, fiscal year support, and aggregated demographics
- Documentation expanded with deployment guides (now consolidated into OVHcloud deployment guide)

---

## Development version 1.0.0 — 2025-12-01 (never published)

### Added

- Core application: clients, outcome plans, progress notes, events, and charts
- Admin settings: agency terminology, feature toggles, and branding
- Client voice features: client-goal fields, progress descriptors, engagement observation, participant reflection, and suggestions with priority
- Qualitative summary for programme reporting
- WCAG 2.2 AA accessibility: semantic HTML, colour contrast, alt text, and ARIA attributes
- Docker Compose deployment for self-hosting

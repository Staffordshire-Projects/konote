# KoNote Web Security

This document describes the security architecture and how to run security checks.

## Security Architecture

### PII Encryption

Client identity and free text are encrypted at rest using **Fernet** (AES-128-CBC + HMAC-SHA256). Scores, dates, program names and staff names are not. See [what is and is not encrypted](docs/security-overview.md#what-is-and-is-not-encrypted).

**Encrypted fields:**
- `ClientFile`: first_name, middle_name, last_name, preferred_name, birth_date
- `User`: email
- `ClientDetailValue`: value (every intake answer)
- `ProgressNote`: notes_text, summary, participant_reflection
- `ProgressNoteTarget`: notes
- `RegistrationSubmission`: first_name, last_name, email, phone
- `Event`: title, description
- `Alert`: content, status_reason
- `AlertCancellationRecommendation`: assessment, review_note
- Plus plan targets, group session notes, portal messages, communications, survey answers and other `_*_encrypted` fields

**How it works:**
- Raw storage uses `_field_name_encrypted` BinaryField
- Property accessors (`client.first_name`) handle encryption/decryption automatically
- The key is in the `FIELD_ENCRYPTION_KEY` environment variable, in a file on the same server. Someone who controls the server can read everything

**Limitation:** Encrypted fields cannot be searched in SQL. Client search loads records into Python and filters in memory. This is acceptable up to ~2,000 clients.

### Access Control (RBAC)

**Program-scoped access:** Users only see clients enrolled in their assigned programs.

**Role hierarchy:** `front_desk` < `staff` < `program_manager`

**Enforcement layers:**
1. **Middleware** (`ProgramAccessMiddleware`) — checks program overlap at URL level
2. **Decorators** (`@minimum_role`) — enforces role requirements
3. **View helpers** (`_get_accessible_clients()`) — filters data before rendering

**Admin users:** Have system configuration access only. They cannot access client data unless also assigned program roles.

**Blocked workers:** A `ClientAccessBlock` (used for DV safety and conflicts of interest) is checked by `ProgramAccessMiddleware` on every client-scoped URL and by `get_program_from_client()`, so it overrides program roles for every page about one client. Pages that cover several clients (participant list, search, home page, staff messages, meetings, group rosters, alert approvals) leave blocked clients out using `get_blocked_client_ids()`. Any new list must do the same. Blocks are made and lifted only through `apps/clients/access_blocks.py`, which writes the audit log and refuses to lift a block for the person it is about. The Django admin site shows blocks but cannot change them.

**Program managers:** Can edit and deactivate only front desk and staff accounts in their own programs. They cannot set anyone's password, and cannot edit administrators or other managers.

**Demo accounts:** Share a published password, so they can only sign in while `DEMO_MODE=true`. Turning demo mode off ends any open demo session. Demo admins cannot change user accounts.

**Django admin site:** `/django-admin/` skips KoNote's program rules, blocks, lockouts and MFA. It is only routed when `DEBUG=True` or `ENABLE_DJANGO_ADMIN=true`. Turn it on only for a short maintenance task, then turn it off again.

### Login Limits and Shared Cache

Login lockouts, rate limits and one-time code checks are stored in a database-backed cache (`konote_cache` table, created at startup by `createcachetable`). It is shared by every gunicorn worker, survives restarts, and keys are separated per agency schema.

- Staff login: 5 failures per internet address **and** 10 failures per account in 15 minutes.
- Staff sign-in codes (TOTP): each code works only once, and 10 wrong codes per account in 15 minutes ends the sign-in attempt.
- Portal: an emailed reset code is cancelled after 5 wrong tries; an invite's verbal code revokes the invite after 5 wrong tries.

### Front-end Libraries

HTMX, Chart.js and Pico CSS are served from `static/vendor/`, not from public CDNs. The Content Security Policy only allows scripts and styles from KoNote's own origin (plus nonced inline scripts). See `static/vendor/README.md` to upgrade them.

### Email on Live Sites

If no email server is configured, production settings use `konote.email_backends.RedactedConsoleBackend`, which drops the email and logs only a warning. Email bodies (reset codes, invite links) are never written to the server log.

### Exports

Individual (client-level) rows are only included for programs the person manages. Exports that contain client data can only be downloaded by the person who created them, while they are still a program manager. Administrators can manage and revoke all export links, and download aggregate exports, but not other people's client-level exports.

### AI Features

Goal drafts, feedback summaries and questions about suggestions send text about participants. They need the **AI on Participant Text** switch, which is off by default and which demo mode does not change, and a service in `INSIGHTS_API_BASE`. There is no fallback to another service, and redirects are refused. Known names and number patterns are removed first, but other identifying details can remain. Each use is in the audit log, without the text.

Metric rationales send metric definitions to OpenRouter if a key is set. See the [AI Provider Guide](docs/ai-provider-guide.md).

### Audit Logging

**Separate database:** Audit logs are stored in a dedicated PostgreSQL database. Set `AUDIT_APP_DB_PASSWORD` so the running app connects as a restricted account (`AUDIT_APP_DB_USER`, default `konote_audit_app`) that can only INSERT and SELECT. At startup, `lockdown_audit_db` runs as the database owner, creates or updates that account and applies the grants. Without `AUDIT_APP_DB_PASSWORD` the app connects as the owner, and the startup log warns that the audit log is not tamper-proof.

**Logged events:**
- All POST/PUT/PATCH/DELETE requests
- Client record views (GET requests to `/clients/*`)
- Login and logout events
- Failed login attempts
- Erasure requests (create, approve, reject, cancel, execute)
- Export creation, download, and revocation

**Fields captured:** user_id, action, resource_type, resource_id, IP address, timestamp

---

## Automatic Startup Security Check

KoNote automatically runs security checks every time the application starts. This protects every deployment — OVHcloud VPS, Docker on a local network — without requiring the deployer to remember to run commands.

### KONOTE_MODE Environment Variable

| Mode | Behaviour |
|------|-----------|
| `production` (default) | **Blocks startup** if critical security checks fail |
| `demo` | **Warns loudly** but allows startup for evaluation |

**Critical checks (block startup in production mode):**
- Encryption key configured and not using default
- SECRET_KEY not using insecure default
- Security middleware (RBAC, Audit) in place

**Warning checks (logged but don't block):**
- DEBUG mode enabled
- Insecure cookie settings

### Demo Mode

For evaluation or testing, set `KONOTE_MODE=demo`:

```bash
# Docker Compose (easiest)
docker-compose -f docker-compose.demo.yml up

# Or set the environment variable
KONOTE_MODE=demo docker-compose up
```

Demo mode shows a clear warning banner:
```
=======================================================
  KoNote IS RUNNING IN DEMO MODE
=======================================================

  Security checks found 2 issue(s):
    - Using default encryption key (not safe for real data)
    - DEBUG=True (should be False in production)

  DO NOT use this instance for real client data.
  Set KONOTE_MODE=production when ready for production use.
=======================================================
```

### Production Mode

Production mode (the default) blocks startup if critical checks fail:
```
=======================================================
  STARTUP BLOCKED - CRITICAL SECURITY FAILURES
=======================================================

  2 critical check(s) failed:
    - Using default encryption key (not safe for real data)
    - Using insecure default SECRET_KEY

  Fix these issues before starting KoNote in production.
  For evaluation/demo, set KONOTE_MODE=demo
=======================================================
```

This ensures that a nonprofit cannot accidentally deploy KoNote with insecure settings.

---

## Running Security Checks

### 1. Security Audit Command (On-Demand)

Comprehensive security audit across encryption, RBAC, audit logging, and configuration.

```bash
# Full audit
python manage.py security_audit

# Verbose output (shows scanned records)
python manage.py security_audit --verbose

# Specific categories only
python manage.py security_audit --category=ENC,RBAC

# JSON output (for CI/CD)
python manage.py security_audit --json

# Fail on warnings (for CI/CD)
python manage.py security_audit --fail-on-warn
```

**Categories:**
- `ENC` — Encryption checks (key configured, round-trip works, no plaintext)
- `RBAC` — Access control checks (user roles, orphaned enrolments)
- `AUD` — Audit logging checks (database accessible, recent entries)
- `CFG` — Configuration checks (DEBUG, cookies, middleware)
- `DOC` — Document storage checks (URL template, domain allowlist)

### 2. Django System Checks (Automatic)

Security checks run automatically with every `manage.py` command.

```bash
# Basic checks
python manage.py check

# Include deployment checks
python manage.py check --deploy
```

**Check IDs:**
- `KoNote.E001` — FIELD_ENCRYPTION_KEY not configured (Error)
- `KoNote.E002` — Security middleware missing (Error)
- `KoNote.W001` — DEBUG=True (Warning, deploy only)
- `KoNote.W002` — SESSION_COOKIE_SECURE=False (Warning, deploy only)

### 3. Document URL Test (Utility)

Test document folder URL generation after configuring document storage.

```bash
# Basic test
python manage.py test_document_url

# Test with specific record ID
python manage.py test_document_url --record-id "REC-2024-042"

# Verify URL is reachable
python manage.py test_document_url --check-reachable
```

### 4. Security Test Suite

Automated tests that verify security properties.

```bash
# Security tests only
python manage.py test tests.test_security

# All tests including security
python manage.py test
```

**Security test files:**

| File | Coverage |
|------|----------|
| `tests/test_security.py` | PII exposure, encryption round-trip, ciphertext validation |
| `tests/test_rbac.py` | Role permissions, program restrictions, admin-only routes |
| `tests/test_encryption.py` | Fernet key format, encrypt/decrypt functions |
| `tests/test_export_permissions.py` | Role-based export access, program scoping, download permissions |
| `tests/test_erasure.py` | Erasure workflow, approval logic, deadlock detection, audit preservation |
| `tests/test_demo_data_separation.py` | Demo/real user isolation, queryset filtering |
| `tests/test_secure_export.py` | Elevated export delay, link expiry, download authorisation |
| `tests/test_canadian_localisation.py` | Canadian spelling, locale settings, currency formatting |

---

## Security Audit Schedule

| Check | Frequency | Run By |
|-------|-----------|--------|
| `security_audit` command | Weekly | Operations |
| `security_audit --json --fail-on-warn` | Every deploy | CI/CD |
| Full test suite | Every pull request | CI/CD |
| `check --deploy` | Every deploy | CI/CD |

---

## Deployment Checklist

Run before every deployment:

```bash
# 1. Security audit
python manage.py security_audit --fail-on-warn

# 2. Django checks
python manage.py check --deploy

# 3. Test suite
python manage.py test

# 4. Document URL (if configured)
python manage.py test_document_url --record-id "TEST-001"
```

---

## Incident Response

### Suspected Data Breach

1. **Run security audit:**
   ```bash
   python manage.py security_audit --verbose
   ```

2. **Check audit logs:**
   ```python
   from apps.audit.models import AuditLog
   # Recent entries
   AuditLog.objects.using("audit").order_by("-event_timestamp")[:100]
   # By user
   AuditLog.objects.using("audit").filter(user_id=123)
   # By action
   AuditLog.objects.using("audit").filter(action="view")
   ```

3. **Rotate encryption key if compromised** (see Key Rotation below)

4. **Notify affected parties** per PIPEDA requirements (Canada) within 72 hours

### Key Rotation

See [Rotating the Encryption Key](docs/security-operations.md#rotating-the-encryption-key). Follow the steps in that order: list both keys, restart, move the data, and only then remove the old key.

The command finds every encrypted field automatically, repeats until no data is left on the old key, and fails if any value cannot be opened.

---

## Known Limitations

1. **Encrypted field search:** Cannot search PII in SQL. In-memory filtering works for ~2,000 clients.

2. **Audit log size:** Grows continuously. Plan for periodic archival of old entries.

3. **Admin privilege separation:** Admin users without program roles cannot access client data. This is by design.

4. **Document storage:** URLs link to external systems (SharePoint, Google Drive). Access control on the external system is separate from KoNote.

### Export Hardening

- **CSV injection protection:** All exported cell values are sanitised with a tab prefix if they start with `=`, `+`, `-`, or `@`. Enforced by `sanitise_csv_value()` in `apps/reports/csv_utils.py`.
- **Filename sanitisation:** Download filenames are restricted to `[A-Za-z0-9_.-]` via `sanitise_filename()` in `apps/reports/csv_utils.py`, preventing path traversal and Content-Disposition header injection.

---

## Security Contacts

**To report a security problem in KoNote itself**, email [gillian.kerr@gmail.com](mailto:gillian.kerr@gmail.com). Please do not open a public issue. Say what you found, the steps to see it, and the version you used. Never include real client information.

**For a problem at one agency** (a lost password, a suspected breach), contact that agency's KoNote administrator.

# KoNote Security Overview

**Last updated:** December 2026 | **Applies to:** KoNote v1.x

> **Disclaimer:** This document describes KoNote's security features. It is not legal advice. Consult your privacy officer or legal counsel to ensure your implementation meets your jurisdiction's requirements.

---

## What KoNote Protects

KoNote stores sensitive client information -- names, dates of birth, contact information, progress notes, and outcome measurements. This is the kind of data that privacy legislation like PIPEDA and PHIPA is designed to protect.

KoNote encrypts the information that identifies a client and what staff and clients write about them. Someone who copied only the database could not read those fields. They could still see scores, dates and program names. Someone who takes control of the server can read everything, because KoNote needs the key to work.

---

## How Security Works

KoNote uses multiple layers of protection. Each layer addresses a different type of risk.

- **Encryption at rest** -- Client names, dates of birth, contact details, notes, goals, messages, and intake and survey answers are encrypted using Fernet, which combines AES-128 encryption with HMAC authentication (a method that detects tampering). See [what is and is not encrypted](#what-is-and-is-not-encrypted).

- **Encryption key** -- Each agency has its own key, generated on its server. It is kept in a settings file there, not in the database or the source code. Keep a copy somewhere else: without the key, encrypted data cannot be recovered.

- **Audit logging** -- Every page or file that shows a client, every change, every export and every sign-in is logged to a separate audit database. The running application cannot change or delete log entries once `AUDIT_APP_DB_PASSWORD` is set. Someone who controls the server still could.

- **Role-based access control** -- Four roles (front desk, staff, program manager, admin) control what each person can see and do. These permissions are enforced on the server, not just in the user interface, so they cannot be bypassed.

- **Export controls** -- Elevated exports (such as bulk data downloads) have built-in time delays and generate audit entries, giving administrators visibility into data movement.

- **Demo and real data separation** -- Demo users never see real client data and real users never see demo data. This separation is enforced at the database query level, not just the interface, so it cannot be accidentally circumvented.

---

## What Is and Is Not Encrypted

| Encrypted in the database | Not encrypted |
|---|---|
| Client names, dates of birth, email addresses and phone numbers | Record IDs |
| Notes, including unsaved drafts, group session notes, and the client's own words | Scores, ratings and progress descriptors |
| Goals and action steps | Names of plan sections and measures |
| Intake answers and survey answers | Questions, and which survey was sent and when |
| Alerts, events, meeting locations, messages and call logs | Dates and types of notes, meetings and events |
| Reasons and comments about consent, discharge, access blocks and erasure | Program enrolment and status, and the names of programs and groups |
| Names of group members and portal users | Relationship labels in circles, and group milestones and outcomes entered before December 2026 |
| Staff email addresses | Staff names and usernames, and the names of funder contacts |

- **Do not identify clients in fields that are not encrypted**, such as a group name or a record ID.
- **The audit log** is not encrypted. It holds record numbers, dates and staff names, not the encrypted fields.
- **Exported files** are not encrypted unless you choose an encrypted export.
- **Backups** hold the database as it is. The copy sent off the server is encrypted again as a whole, with a separate key.

### Who can still read the data

The key is on the same server as the database. This protects a stolen copy of the database. It does not protect against someone who controls the server, such as an intruder with administrator access or a hosting company that is compelled to give access. Hosting in Canada with a company that has no foreign parent reduces that risk, but no KoNote setting removes it.

---

## Trust, But Verify

KoNote is open-source software licensed under the MIT licence. Unlike proprietary case management tools, any agency can verify our security claims independently -- no vendor permission needed.

Three ways to verify:

1. **AI code review** -- Use a free AI-powered code review tool. We provide ready-made review prompts to make this straightforward.
2. **Internal review** -- Have your IT staff or consultant clone the public repository and review the code directly.
3. **Professional audit** -- Hire a security firm for a penetration test. They get full access to the source code, which makes audits faster and more thorough.

Automated tests, including security tests, run on every pull request, and their results are public. For details, see the [Independent Review Guide](independent-review.md).

---

## Authentication Options

KoNote supports two ways for users to sign in.

- **Azure AD Single Sign-On (recommended for agencies using Microsoft 365)** -- Users sign in with their existing Microsoft account. Multi-factor authentication is handled by Microsoft and can be required by your organisation's IT policies.

- **Local passwords with Argon2 hashing** -- For agencies without Microsoft 365. Argon2 is the current industry standard for secure password storage, designed to resist brute-force attacks.

While PIPEDA does not explicitly mandate multi-factor authentication, the Privacy Commissioner increasingly considers it a reasonable safeguard for sensitive data. Agencies handling health or social service data should treat MFA as expected.

---

## Compliance Support

KoNote provides technical safeguards, but compliance also requires organisational measures. The table below shows the division of responsibility.

| KoNote provides | Your agency still needs |
|---|---|
| Encryption of client identity and free text | Privacy policies tailored to your services |
| Role-based access control | Consent procedures for data collection |
| A log of who saw and changed client records | Staff training on privacy and security |
| Session timeouts for inactive users | A breach response plan |
| Data erasure workflows (PIPEDA/PHIPA) | Data retention policies |
| Export monitoring and controls | Data processing agreements with your hosting provider |

For agencies completing Privacy Impact Assessments, see the PIA Template Answers document for pre-written responses covering KoNote's technical controls.

---

## Security Documentation Map

KoNote's security documentation is organised by audience. Start with the document that matches your role:

| Document | Audience | What it covers |
|----------|----------|----------------|
| **This document** ([Security Overview](security-overview.md)) | Decision-makers, board members | What KoNote protects, what is not encrypted, compliance support |
| [Security (Admin Guide)](admin/security.md) | Agency admins | Encryption setup, audit logs, backup/restore, erasure, incident response |
| [Security Operations](security-operations.md) | IT staff, consultants | Detailed operational procedures -- key rotation, audit DB lockdown, export controls |
| [Security Architecture](security-architecture.md) | Developers, security auditors | Technical deep-dive -- middleware pipeline, encryption implementation, RBAC enforcement |
| [Independent Review Guide](independent-review.md) | Anyone verifying claims | How to run your own security review (AI-assisted or professional) |
| [PIA Template Answers](pia-template-answers.md) | Privacy officers, legal | Pre-written responses for Privacy Impact Assessments |
| [SECURITY.md](../SECURITY.md) | Security researchers | How to report vulnerabilities privately |

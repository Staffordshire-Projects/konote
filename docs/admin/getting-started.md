# Getting Started

How to set up a new KoNote instance for your agency.

**Time estimate:** about 10 minutes for the start page and your first group or participant.

---

## Creating the First Admin Account

Every new KoNote instance starts with no users. You need to create the first admin from the command line before anyone can log in:

```bash
# Docker:
docker-compose exec web python manage.py createsuperuser

# Direct (OVHcloud VPS):
python manage.py createsuperuser
```

You'll be prompted for a **username** and **password**. This creates a user with full admin access (`is_admin=True`).

> **Demo mode shortcut:** If `DEMO_MODE=true`, the seed process automatically creates a `demo-admin` user with password `demo1234`. You can log in with that immediately and skip this step.

---

## First Login

**Azure AD (Office 365):**
1. Navigate to your KoNote URL
2. Click **Login with Azure AD**
3. Enter your work email and password
4. An admin must then assign your program roles through the web interface

**Local authentication:**
1. Navigate to your KoNote URL
2. Enter the username and password you created above

---

## Instance Settings

Control your organisation's branding and behaviour.

1. Open **Admin** -> **Settings**
2. Click **Instance Settings**
3. Configure:

| Field | What it does | Example |
|-------|--------------|---------|
| **Product Name** | Shown in header and titles | "Youth Housing -- KoNote" |
| **Support Email** | Displayed in footer | support@agency.ca |
| **Logo URL** | Your organisation's logo | https://example.com/logo.png |
| **Session Timeout** | Minutes before auto-logout | 30 |

4. Click **Save**

---

## The Start Page: Five Questions

The first time an administrator signs in to a new KoNote, five questions appear:

1. **What does your agency do?** Choose a starter kit: youth sports and recreation, confidential counselling, or family and community services. The kit sets the words, pages, intake fields and measures you start with.
2. **What is your agency called?**
3. **What programs do you run?** One on each line.
4. **Would it harm someone if others learned they come to you?** If yes, every program you listed becomes confidential and the strictest access level is used. A confidential program cannot be changed back.
5. **What will you do in KoNote yourself?** Without a role in a program, an administrator does not see participants' files.

Then a short list shows what to do next: add your first group or participant, invite staff, name a privacy contact and turn on two-step sign-in.

The start page works once, on a new site. Change anything later in **Admin** -> **Settings**.

| | Youth sports and recreation | Confidential counselling | Family and community services |
|---|---|---|---|
| **Words** | Player, Coach, Team, Practice | Client, Counsellor, Goal | Participant, Worker, Goal |
| **Work** | Groups and attendance | One-on-one | Both |
| **Access level** | Open Access | Clinical Safeguards | Role-Based |
| **Extra forms** | Guardian, health and safety, permissions | "Safe to leave a message?" | Demographics, seen by administrators only |
| **Measures on** | Connection to the group | Goal Progress, PHQ-9, GAD-7 | Goal Progress, Satisfaction |

---

## Apply Setup Command

The `apply_setup` command creates a full agency configuration from a single JSON file. It is useful when a consultant or implementation lead wants to set up a new instance quickly and consistently.

Most agencies do not need it: the start page does the same work. The three starter kits in `seeds/starter_kits/` are complete examples of the format.

The command stops, and changes nothing, if the file contains a word, feature or measure that KoNote does not know.

### How It Works

```bash
# Apply a configuration file
python manage.py apply_setup config.json

# Preview without making changes
python manage.py apply_setup config.json --dry-run
```

The command will create, in order:

1. **Instance settings** -- product name, logo, support email
2. **Terminology overrides** -- customised terms (e.g., "Client" -> "Participant")
3. **Feature toggles** -- which modules to enable or disable
4. **Programs** -- service lines with names, descriptions, and colours
5. **Plan templates** -- complete templates with sections and targets
6. **Custom field groups and fields** -- agency-specific data fields
7. **Metric enable/disable flags** -- which metrics from the library to activate

### Configuration File Format

The configuration file is a JSON document. Here is a simplified example:

```json
{
  "instance_settings": {
    "product_name": "Youth Services -- KoNote",
    "support_email": "support@agency.ca"
  },
  "terminology": {
    "client": "Participant",
    "target": "Goal"
  },
  "features": {
    "programs": true,
    "events": true,
    "alerts": false
  },
  "programs": [
    {
      "name": "Youth Housing",
      "description": "Transitional housing support for youth aged 16-24",
      "colour_hex": "#6366F1"
    }
  ],
  "metrics_enabled": ["PHQ-9 (Depression)", "GAD-7 (Anxiety)"]
}
```

### Important Notes

- The command is **not idempotent** -- running it twice creates duplicates. Clear the database or remove items manually before re-running.
- User accounts, custom metrics, and client data imports are handled separately through their own workflows.

---

## Troubleshooting

### Q: I see a login error
**A:** For Azure AD, check your email is registered. For local auth, confirm credentials with an admin.

### Q: Can I change settings later?
**A:** Yes. All settings can be changed at any time through the admin interface.

---

## Next Steps

After initial setup, continue with:
- [Features & Modules](features-and-modules.md) -- enable the modules your agency needs
- [Terminology](terminology.md) -- customise the language
- [Users & Roles](users-and-roles.md) -- create staff accounts

---

[Back to Admin Guide](index.md)

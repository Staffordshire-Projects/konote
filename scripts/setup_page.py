#!/usr/bin/env python3
"""The web page that finishes setting up a new KoNote server.

Started by scripts/install.sh, which prints a private link to it. It runs on
the server itself, so keys and passwords are never sent anywhere else. It needs
only Python's standard library, and it removes itself when setup is finished.

What has been done so far is kept in .setup.json, without any password. Keys go
straight into .env. Running install.sh again carries on from there.
"""
import hmac
import html
import http.client
import json
import os
import re
import secrets
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from base64 import urlsafe_b64encode
from datetime import date
from http.cookies import SimpleCookie
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
ENV_FILE = ROOT / ".env"
STATE_FILE = ROOT / ".setup.json"
IMAGE = "ghcr.io/staffordshire-projects/konote"
HEALTHCHECKS = "https://healthchecks.io/api/v3/checks/"
STAGES = ["questions", "installing", "keys", "account", "alerts", "copies", "done"]
TIME_ZONES = [
    ("America/Toronto", "Eastern (Ontario, Québec)"),
    ("America/Halifax", "Atlantic (New Brunswick, Nova Scotia, P.E.I.)"),
    ("America/St_Johns", "Newfoundland"),
    ("America/Winnipeg", "Central (Manitoba)"),
    ("America/Regina", "Saskatchewan"),
    ("America/Edmonton", "Mountain (Alberta, N.W.T.)"),
    ("America/Whitehorse", "Yukon"),
    ("America/Vancouver", "Pacific (British Columbia)"),
]
STORAGE = {
    "tor": ("Toronto", "https://s3.ca-east-tor.io.cloud.ovh.net"),
    "bhs": ("Beauharnois", "https://s3.bhs.io.cloud.ovh.net"),
}
IDLE_LIMIT = 6 * 60 * 60

DOMAIN = ""
CODE = ""
LOCK = threading.RLock()
# Shown on the page and forgotten when the page stops. Never written to disk.
MEMORY = {"progress": "", "error": "", "backup_key": "", "busy": False, "last_seen": time.time()}


# --- Settings ----------------------------------------------------------------

def load_state():
    try:
        return json.loads(STATE_FILE.read_text())
    except FileNotFoundError:
        return {"stage": "questions"}


def save_state(**changes):
    with LOCK:
        state = {**load_state(), **changes}
        write_private(STATE_FILE, json.dumps(state))


def write_private(path, text):
    """Replace a file in one step, readable by root only."""
    draft = path.with_name(path.name + ".new")
    draft.unlink(missing_ok=True)
    with os.fdopen(os.open(draft, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "w") as handle:
        handle.write(text)
    os.replace(draft, path)


def read_env():
    if not ENV_FILE.exists():
        return {}
    lines = ENV_FILE.read_text().splitlines()
    return dict(line.split("=", 1) for line in lines if "=" in line and not line.startswith("#"))


def update_env(**changes):
    with LOCK:
        lines = ENV_FILE.read_text().splitlines()
        kept = [line for line in lines if line.split("=", 1)[0] not in changes]
        write_private(ENV_FILE, "\n".join(kept + [f"{k}={v}" for k, v in changes.items()]) + "\n")


def new_env(live, time_zone):
    """The settings of a new site. Every key is made here, on this server."""
    release = run("git", "describe", "--tags", "--exact-match", check=False).strip()
    if not re.fullmatch(r"v\d+\.\d+\.\d+", release):
        release = ""
    values = {
        "SECRET_KEY": secrets.token_urlsafe(50),
        "FIELD_ENCRYPTION_KEY": urlsafe_b64encode(os.urandom(32)).decode(),
        "EMAIL_HASH_KEY": secrets.token_urlsafe(32),
        "POSTGRES_USER": "konote",
        "POSTGRES_PASSWORD": secrets.token_urlsafe(32),
        "POSTGRES_DB": "konote",
        "AUDIT_POSTGRES_USER": "audit_writer",
        "AUDIT_POSTGRES_PASSWORD": secrets.token_urlsafe(32),
        "AUDIT_POSTGRES_DB": "konote_audit",
        "AUDIT_APP_DB_PASSWORD": secrets.token_urlsafe(32),
        "DOMAIN": DOMAIN,
        "ALLOWED_HOSTS": f"{DOMAIN},localhost",
        "CSRF_TRUSTED_ORIGINS": f"https://{DOMAIN}",
        "AUTH_MODE": "local",
        "KONOTE_MODE": "production",
        "DEMO_MODE": "false" if live else "true",
        "KONOTE_TIMEZONE": time_zone,
        "KONOTE_VERSION": release or run("git", "rev-parse", "--short", "HEAD").strip(),
    }
    if release:
        values["KONOTE_RELEASE"] = release
        values["COMPOSE_FILE"] = "docker-compose.yml:docker-compose.release.yml"
    text = "# KoNote settings. Keep this file private: it holds the keys.\n"
    text += "# What each one does: .env.example\n"
    return text + "".join(f"{key}={value}\n" for key, value in values.items())


# --- Commands ----------------------------------------------------------------

class SetupError(Exception):
    """A message for the person at the page."""


def run(*command, check=True, extra_env=None, timeout=1800):
    result = subprocess.run(
        command, cwd=ROOT, capture_output=True, text=True, timeout=timeout,
        env={**os.environ, **(extra_env or {})}, stdin=subprocess.DEVNULL,
    )
    if check and result.returncode:
        print(result.stdout[-3000:], result.stderr[-3000:], file=sys.stderr, flush=True)
        raise SetupError(f"This step failed: {command[0]} {command[1] if len(command) > 1 else ''}")
    return result.stdout


def compose(*command, **kwargs):
    return run("docker", "compose", *command, **kwargs)


def ask_konote(method, path, body=None, cookies=""):
    """Talk to KoNote inside the server, as the web proxy would."""
    connection = http.client.HTTPConnection("127.0.0.1", 8000, timeout=30)
    headers = {"Host": "localhost", "X-Forwarded-Proto": "https", "Cookie": cookies, "Referer": "https://localhost/"}
    if body is not None:
        headers["Content-Type"] = "application/x-www-form-urlencoded"
    try:
        connection.request(method, path, body, headers)
        response = connection.getresponse()
        jar = SimpleCookie()
        for value in response.headers.get_all("Set-Cookie") or []:
            jar.load(value)
        return response, response.read().decode("utf-8", "replace"), jar
    finally:
        connection.close()


def konote_is_open():
    try:
        return ask_konote("GET", "/auth/login/")[0].status == 200
    except (OSError, http.client.HTTPException):
        return False


# --- Installing --------------------------------------------------------------

def in_background(work):
    """Run one long step at a time and keep its message for the page."""
    with LOCK:
        if MEMORY["busy"]:
            return
        MEMORY.update(busy=True, error="")

    def job():
        try:
            work()
        except SetupError as error:
            MEMORY["error"] = str(error)
        except Exception as error:  # noqa: BLE001 - shown to the person, details in the log
            print(repr(error), file=sys.stderr, flush=True)
            MEMORY["error"] = "Something unexpected went wrong."
        finally:
            MEMORY["busy"] = False

    threading.Thread(target=job, daemon=True).start()


def install():
    settings = read_env()
    MEMORY["progress"] = "Installing Ubuntu's security updates"
    zone = settings["KONOTE_TIMEZONE"]
    if Path("/run/systemd/system").exists():
        run("timedatectl", "set-timezone", zone, check=False)
    Path("/etc/apt/apt.conf.d/51konote").write_text(
        "// Security updates install by themselves. Those that need a restart wait for the night.\n"
        'APT::Periodic::Update-Package-Lists "1";\nAPT::Periodic::Unattended-Upgrade "1";\n'
        'Unattended-Upgrade::Automatic-Reboot "true";\nUnattended-Upgrade::Automatic-Reboot-Time "03:30";\n'
    )
    run("apt-get", "upgrade", "-y", "-q", extra_env={"DEBIAN_FRONTEND": "noninteractive"})

    MEMORY["progress"] = "Downloading KoNote"
    release = settings.get("KONOTE_RELEASE")
    images = [f"{IMAGE}:{release}", f"{IMAGE}-ops:{release}"]
    if not release or not all(
        subprocess.run(["docker", "pull", "-q", image], capture_output=True).returncode == 0 for image in images
    ):
        MEMORY["progress"] = "Preparing KoNote on this server (this can take ten minutes)"
        compose("build", "web", "ops")

    MEMORY["progress"] = "Starting KoNote"
    (ROOT / "backups").mkdir(exist_ok=True)
    (ROOT / "backups").chmod(0o700)
    compose("up", "-d", "--no-build", "db", "audit_db", "web", "ops", "autoheal")
    for _ in range(200):
        if konote_is_open():
            break
        time.sleep(3)
    else:
        raise SetupError("KoNote was installed but did not start.")
    make_backup_key()
    save_state(stage="keys")


def make_backup_key():
    """The private half is shown once and is never kept on this server."""
    if MEMORY["backup_key"]:
        return
    pair = compose("exec", "-T", "ops", "age-keygen")
    private = re.search(r"^AGE-SECRET-KEY-\S+", pair, re.M)
    public = re.search(r"^# public key: (\S+)", pair, re.M)
    if not (private and public):
        raise SetupError("The backup key could not be made.")
    update_env(BACKUP_PUBLIC_KEY=public[1])
    MEMORY["backup_key"] = private[0]


# --- The answers -------------------------------------------------------------

def answer_questions(form):
    site, zone = form.get("site"), form.get("time_zone")
    if site not in ("live", "demo") or zone not in dict(TIME_ZONES):
        raise SetupError("Answer both questions.")
    if not ENV_FILE.exists():
        write_private(ENV_FILE, new_env(site == "live", zone))
    save_state(stage="installing")
    in_background(install)


def answer_installing(form):
    in_background(install)


def answer_keys(form):
    if not MEMORY["backup_key"]:
        raise SetupError("The backup key has changed. Save the sheet again.")
    typed = re.sub(r"\s", "", form.get("typed", ""))
    key = read_env()["FIELD_ENCRYPTION_KEY"].rstrip("=")
    if not hmac.compare_digest(typed.rstrip("=").encode(), key[-6:].encode()):
        raise SetupError("Those are not the last 6 characters of the encryption key. Look at the copy you saved.")
    typed = re.sub(r"\s", "", form.get("typed_backup", "")).upper()
    if not hmac.compare_digest(typed.encode(), MEMORY["backup_key"][-6:].encode()):
        raise SetupError("Those are not the last 6 characters of the backup key. Look at the copy you saved.")
    MEMORY["backup_key"] = ""
    save_state(stage="account")


CREATE_ACCOUNT = """
import os
from django.contrib.auth.password_validation import validate_password
from django.core.exceptions import ValidationError
from apps.auth_app.models import User
name, password = os.environ["SETUP_USERNAME"], os.environ["SETUP_PASSWORD"]
user = User(username=name, display_name=os.environ["SETUP_NAME"])
try:
    validate_password(password, user)
    if User.objects.filter(username=name).exists():
        raise ValidationError("That username is already taken.")
    User.objects.create_superuser(name, password, display_name=user.display_name)
    print("SETUP-OK")
except ValidationError as error:
    print("SETUP-ERROR " + " ".join(error.messages))
"""


def answer_account(form):
    name, username = form.get("name", "").strip(), form.get("username", "").strip()
    password = form.get("password", "")
    if not name or not re.fullmatch(r"[\w.@+-]{3,150}", username):
        raise SetupError("Enter a name, and a username of at least 3 letters or numbers without spaces.")
    if password != form.get("password_again"):
        raise SetupError("The two passwords are not the same.")
    result = compose(
        "exec", "-T", "-e", "SETUP_NAME", "-e", "SETUP_USERNAME", "-e", "SETUP_PASSWORD",
        "web", "python", "manage.py", "shell", "-c", CREATE_ACCOUNT,
        extra_env={"SETUP_NAME": name, "SETUP_USERNAME": username, "SETUP_PASSWORD": password},
    )
    problem = re.search(r"^SETUP-ERROR (.+)", result, re.M)
    if problem:
        raise SetupError(problem[1])
    if "SETUP-OK" not in result or not can_sign_in(username, password):
        raise SetupError("The account was made, but signing in with it did not work.")
    save_state(stage="alerts", username=username)


def can_sign_in(username, password):
    _, page, jar = ask_konote("GET", "/auth/login/")
    token = re.search(r'name="csrfmiddlewaretoken" value="([^"]+)"', page)
    if not token:
        return False
    cookies = "; ".join(f"{name}={morsel.value}" for name, morsel in jar.items())
    body = urllib.parse.urlencode(
        {"csrfmiddlewaretoken": token[1], "username": username, "password": password}
    )
    response, _, _ = ask_konote("POST", "/auth/login/", body, cookies)
    return response.status == 302


def fetch(url, data=None, headers=None):
    request = urllib.request.Request(url, data=data, headers=headers or {})
    with urllib.request.urlopen(request, timeout=20) as response:
        return response.read()


def make_check(key, name, description, period, grace):
    body = {
        "name": name, "desc": description, "timeout": period, "grace": grace, "channels": "*", "unique": ["name"],
    }
    answer = fetch(HEALTHCHECKS, json.dumps(body).encode(), {"X-Api-Key": key, "Content-Type": "application/json"})
    return json.loads(answer)["ping_url"]


def answer_alerts(form):
    if form.get("skip"):
        save_state(stage="copies", alerts="skipped")
        return
    if form.get("arrived"):
        save_state(stage="copies", alerts="ready")
        return
    if form.get("again") and read_env().get("HEALTHCHECK_PING_URL"):
        send_test_alert()
        return
    key = form.get("api_key", "").strip()
    if not re.fullmatch(r"[\w-]{20,100}", key):
        raise SetupError("That does not look like an API key.")
    try:
        site = make_check(key, "KoNote does not open", (
            f"{DOMAIN}: staff may not be able to open KoNote. Nothing has been deleted. "
            "Restart the server from the OVHcloud control panel. If that does not help, see docs/looking-after-konote.md."
        ), 300, 900)
        backup = make_check(key, "KoNote backup or server problem", (
            f"{DOMAIN}: no good backup for a day, or the server needs attention. Staff can keep working. "
            "The last message says what is wrong. Fix it today: docs/looking-after-konote.md."
        ), 86400, 7200)
        update_env(SITE_CHECK_PING_URL=site, HEALTHCHECK_PING_URL=backup)
        send_test_alert()
    except urllib.error.HTTPError as error:
        reasons = {401: "Healthchecks.io did not accept that key. Copy the read-write key.",
                   403: "That Healthchecks.io account has no room for more checks."}
        raise SetupError(reasons.get(error.code, "Healthchecks.io could not do that. Try again.")) from error
    except OSError as error:
        raise SetupError("Healthchecks.io could not be reached. Try again.") from error
    compose("up", "-d", "--no-build", "ops")
    save_state(alerts="testing")


def send_test_alert():
    """A good signal first: an alert is sent only when a check goes from good to bad."""
    url = read_env()["HEALTHCHECK_PING_URL"]
    fetch(url)
    fetch(url + "/fail", b"This is only a test. KoNote is being set up.")


def answer_copies(form):
    if form.get("skip"):
        save_state(stage="done", copies="skipped")
        in_background(finish)
        return
    values = {name: form.get(name, "").strip() for name in ("bucket", "access", "secret")}
    if form.get("place") not in STORAGE or not all(re.fullmatch(r"[A-Za-z0-9./_=+-]+", v) for v in values.values()):
        raise SetupError("Fill in every box.")
    update_env(
        BACKUP_S3_ENDPOINT=STORAGE[form["place"]][1], BACKUP_S3_BUCKET=values["bucket"],
        BACKUP_S3_ACCESS_KEY=values["access"], BACKUP_S3_SECRET_KEY=values["secret"],
    )
    compose("up", "-d", "--no-build", "ops")
    result = compose("exec", "-T", "ops", "/usr/local/bin/ops-backup.sh", check=False)
    if "Off-server copies: sent" not in result:
        print(result, file=sys.stderr, flush=True)
        raise SetupError("The storage did not accept a backup. Check the four answers and the policy, then try again.")
    save_state(stage="done", copies="ready")
    in_background(finish)


def finish():
    """Hand the web address over to KoNote and remove this page."""
    if load_state().get("copies") == "skipped":
        compose("exec", "-T", "ops", "/usr/local/bin/ops-backup.sh", check=False)
    time.sleep(3)  # let the browser load the last page
    run("docker", "rm", "-f", "konote-setup", check=False)
    compose("up", "-d", "--no-build")
    STATE_FILE.unlink(missing_ok=True)
    Path("/run/konote-setup.pid").unlink(missing_ok=True)
    os._exit(0)


ANSWERS = {
    "questions": answer_questions, "installing": answer_installing, "keys": answer_keys,
    "account": answer_account, "alerts": answer_alerts, "copies": answer_copies,
}


# --- The pages ---------------------------------------------------------------

STYLE = """
main{max-width:44rem;margin:2rem auto;padding:0 1rem}.steps{color:#4a5568;font-size:.9rem}
.error{border-left:4px solid #b3261e;background:#fdecea;color:#5f1410;padding:.75rem 1rem;margin:1rem 0}
.sheet{border:2px solid #1f2933;padding:1rem;margin:1rem 0}.sheet code{display:block;word-break:break-all;font-size:1rem;
margin:.25rem 0 1rem;padding:.5rem}fieldset label{margin-bottom:.5rem}small{display:block}
@media print{body *{visibility:hidden}.sheet,.sheet *{visibility:visible}.sheet{position:absolute;top:0;left:0;width:100%}}
"""


def esc(value):
    return html.escape(str(value), quote=True)


def page(title, body, script=""):
    step = STAGES.index(load_state()["stage"])
    where = f'<p class="steps">Step {step + 1} of {len(STAGES)}</p>'
    error = f'<p class="error" role="alert">{esc(MEMORY["error"])}</p>' if MEMORY["error"] else ""
    return (
        '<!DOCTYPE html><html lang="en-CA" data-theme="light"><head><meta charset="utf-8">'
        '<meta name="viewport" content="width=device-width, initial-scale=1">'
        f'<title>{esc(title)} - KoNote setup</title><link rel="stylesheet" href="/pico.css"><style>{STYLE}</style></head>'
        f'<body><main>{where}<h1>{esc(title)}</h1>{error}{body}</main>'
        + (f"<script>{script}</script>" if script else "") + "</body></html>"
    )


def form(stage, fields, button, extra="", minor=False):
    look = ' class="outline secondary"' if minor else ""
    return f'<form method="post" action="/{stage}">{fields}<button type="submit"{look}>{esc(button)}</button></form>{extra}'


def show_questions():
    zones = "".join(f'<option value="{esc(z)}">{esc(label)}</option>' for z, label in TIME_ZONES)
    return page("Set up KoNote", form("questions", f"""
<p><strong>KoNote is a pre-release. Do not use it for real client information yet.</strong> Try it with made-up people.</p>
<p>This takes about 20 minutes. You will need a password manager and an email address for alerts.</p>
<fieldset><legend><strong>What is this site for?</strong></legend>
<label><input type="radio" name="site" value="live" required> A private site. Only people with an account can sign in.</label>
<label><input type="radio" name="site" value="demo"> A demo. Anyone who opens it can sign in and see made-up participants.
Never put real people on it.</label></fieldset>
<label>Time zone<select name="time_zone">{zones}</select></label>""", "Install KoNote"))


def show_installing():
    if MEMORY["error"] or not MEMORY["busy"]:
        help_text = "<p>The keys and settings are kept, so it is safe to try again. "
        help_text += "The details are in <code>/var/log/konote-setup.log</code> on the server.</p>"
        return page("Installing KoNote", help_text + form("installing", "", "Try again"))
    return page("Installing KoNote", f"""
<p role="status" aria-live="polite" id="now" aria-busy="true">{esc(MEMORY["progress"])}...</p>
<p>This takes from 5 to 15 minutes. You can leave this page and come back to the same link.</p>""", """
setInterval(async()=>{try{const r=await (await fetch('/status')).json();
if(r.stage!=='installing'||r.error||!r.busy)location.reload();else{const n=document.getElementById('now');
if(n.textContent!==r.progress+'...')n.textContent=r.progress+'...'}}catch(e){}},3000)""")


def show_keys():
    if not MEMORY["backup_key"]:
        # The page was restarted before the sheet was saved, so make a new pair
        make_backup_key()
    settings = read_env()
    return page("Save the recovery sheet", f"""
<p><strong>If these keys are lost, nobody can bring your information back. Not even us.</strong>
The backup key is shown only now.</p>
<div class="sheet"><h2>KoNote recovery sheet</h2><p>{esc(DOMAIN)}, {date.today().isoformat()}</p>
Encryption key (FIELD_ENCRYPTION_KEY): makes names and notes readable.<code>{esc(settings["FIELD_ENCRYPTION_KEY"])}</code>
Backup key: opens the copies kept away from the server.<code>{esc(MEMORY["backup_key"])}</code>
Email key (EMAIL_HASH_KEY): lets KoNote find people by email.<code>{esc(settings["EMAIL_HASH_KEY"])}</code>
<p>To recover from a lost server, see "If the server is lost" in docs/looking-after-konote.md.</p></div>
<button type="button" class="secondary" onclick="window.print()">Print this sheet</button>
<ol><li>Copy all three keys into a password manager that two people at the agency can open.</li>
<li>Print the sheet, seal it in an envelope and lock it away.</li>
<li>Do not keep it in email or a shared drive.</li></ol>""" + form("keys", """
<p>Now open the copy you saved and type from it:</p>
<label>Last 6 characters of the encryption key<input name="typed" autocomplete="off" required>
<small>You can leave out the = sign.</small></label>
<label>Last 6 characters of the backup key<input name="typed_backup" autocomplete="off" required></label>""",
        "I saved all three keys"))


def show_account():
    return page("Make your own account", form("account", """
<p>This is the first administrator. An administrator changes settings and invites staff, and does not see
participants' files unless given a role in a program.</p>
<label>Your name<input name="name" autocomplete="name" maxlength="150" required></label>
<label>Username<input name="username" autocomplete="username" required></label>
<label>Password<input type="password" name="password" autocomplete="new-password" minlength="10" required>
<small>At least 10 characters. Save it in your password manager.</small></label>
<label>Password again<input type="password" name="password_again" autocomplete="new-password" required></label>""",
        "Make the account"))


def show_alerts():
    skip = form("alerts", '<input type="hidden" name="skip" value="1">', "Do this later", minor=True)
    if load_state().get("alerts") == "testing":
        return page("Did the test alert arrive?", """
<p>A test was just sent. The email comes from Healthchecks.io and says that
"KoNote backup or server problem" is down. Look in the junk folder too.</p>"""
                    + form("alerts", '<input type="hidden" name="arrived" value="1">', "Yes, it arrived")
                    + form("alerts", '<input type="hidden" name="again" value="1">', "Send it again", minor=True) + skip)
    return page("Who should be told if something breaks?", """
<p>A server that is down cannot say so. Healthchecks.io watches from outside and sends an email if KoNote stops
opening, a backup fails or the disk fills up. It is free for this use, and it never gets participant information.</p>
<ol><li>Make an account at <a href="https://healthchecks.io" target="_blank" rel="noopener">healthchecks.io</a>
with the email address that should get the alerts.</li>
<li>Under <strong>Integrations</strong>, add the email address of a second person.</li>
<li>Under <strong>Settings</strong>, create an API key and copy the read-write key.</li></ol>""" + form("alerts", """
<label>API key<input name="api_key" autocomplete="off" required>
<small>Used once, to set up two alerts. It is not saved.</small></label>""", "Set up alerts and send a test", skip))


def show_copies():
    places = "".join(f'<option value="{key}">{name}</option>' for key, (name, _) in STORAGE.items())
    return page("Keep a copy away from this server", """
<p>KoNote makes a backup every night on this server. If the server is lost, those are lost too. This sends an
encrypted copy to storage in another Canadian city. It costs less than a dollar a month for most agencies.</p>
<p>First follow the steps in
<a href="https://github.com/Staffordshire-Projects/konote/blob/main/docs/install-konote.md#storage-for-backups"
target="_blank" rel="noopener">Storage for backups</a>. Then fill in what you made.</p>""" + form("copies", f"""
<label>Where is the storage?<select name="place">{places}</select>
<small>Choose a different city from your server's.</small></label>
<label>Name of the storage container<input name="bucket" autocomplete="off" required></label>
<label>Access key<input name="access" autocomplete="off" required></label>
<label>Secret key<input type="password" name="secret" autocomplete="off" required></label>""",
        "Send the first copy", form("copies", '<input type="hidden" name="skip" value="1">', "Do this later", minor=True)))


def show_done():
    state = load_state()
    left = []
    if state.get("alerts") != "ready":
        left.append("Set up alerts. Until then, nobody is told if KoNote or its backups stop.")
    if state.get("copies") != "ready":
        left.append("Set up copies away from this server. Until then, a lost server means lost records.")
    todo = ""
    if left:
        todo = "<h2>Before you add real participants</h2><ul>" + "".join(f"<li>{esc(item)}</li>" for item in left)
        todo += "</ul><p>The steps are in docs/looking-after-konote.md.</p>"
    return page("KoNote is ready", f"""{todo}
<p id="wait" role="status">Opening your site...</p>
<p>Sign in as <strong>{esc(state.get("username", ""))}</strong>. Five questions then set KoNote up for your agency.</p>
<p><a id="go" role="button" href="https://{esc(DOMAIN)}/auth/login/" hidden>Open KoNote</a></p>""", """
const t=setInterval(async()=>{try{const r=await fetch('/auth/login/',{cache:'no-store'});
if(r.ok&&(await r.text()).includes('csrfmiddlewaretoken')){clearInterval(t);document.getElementById('wait').hidden=true;
document.getElementById('go').hidden=false}}catch(e){}},3000)""")


SHOW = {
    "questions": show_questions, "installing": show_installing, "keys": show_keys, "account": show_account,
    "alerts": show_alerts, "copies": show_copies, "done": show_done,
}


class Handler(BaseHTTPRequestHandler):
    server_version = "KoNoteSetup"
    sys_version = ""

    def log_message(self, *args):
        pass  # the address holds the private code, so do not log it

    def reply(self, status, body, kind="text/html; charset=utf-8", **headers):
        body = body if isinstance(body, bytes) else body.encode()
        self.send_response(status)
        self.send_header("Content-Type", kind)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("Referrer-Policy", "same-origin")
        self.send_header("X-Frame-Options", "DENY")
        self.send_header("X-Content-Type-Options", "nosniff")
        for name, value in headers.items():
            self.send_header(name.replace("_", "-"), value)
        self.end_headers()
        self.wfile.write(body)

    def allowed(self):
        cookie = SimpleCookie(self.headers.get("Cookie", "")).get("konote_setup")
        if cookie and hmac.compare_digest(cookie.value.encode(), CODE.encode()):
            MEMORY["last_seen"] = time.time()
            return True
        self.reply(403, "<!DOCTYPE html><title>KoNote setup</title><p>Open the private link that install.sh showed you. "
                        "To get a new one, run it again.</p>")
        return False

    def do_GET(self):
        path = self.path.split("?")[0]
        if path.startswith("/setup/"):
            if not hmac.compare_digest(path[7:].encode(), CODE.encode()):
                return self.reply(403, "This link is not valid. Run install.sh again to get a new one.", "text/plain")
            cookie = f"konote_setup={CODE}; Path=/; HttpOnly; Secure; SameSite=Strict"
            # A page rather than a redirect: SameSite=Strict cookies are left out after one
            return self.reply(200, '<!DOCTYPE html><title>KoNote setup</title><script>location.replace("/")</script>'
                                   '<a href="/">Continue</a>', Set_Cookie=cookie)
        if path == "/pico.css":
            return self.reply(200, (ROOT / "static/vendor/pico-2.1.1.min.css").read_bytes(), "text/css")
        if path not in ("/", "/status"):
            return self.reply(404, "Not found", "text/plain")
        if not self.allowed():
            return None
        stage = load_state()["stage"]
        if path == "/status":
            status = {"stage": stage, **{k: MEMORY[k] for k in ("progress", "error", "busy")}}
            return self.reply(200, json.dumps(status), "application/json")
        try:
            body = SHOW[stage]()
        except SetupError as error:
            return self.reply(500, esc(error))
        if stage != "installing":
            MEMORY["error"] = ""
        return self.reply(200, body)

    def do_POST(self):
        if not self.allowed():
            return None
        if self.headers.get("Origin") != f"https://{DOMAIN}":
            return self.reply(403, "Refused", "text/plain")
        length = int(self.headers.get("Content-Length") or 0)
        if length > 20000:
            return self.reply(413, "Too long", "text/plain")
        fields = {k: v[0] for k, v in urllib.parse.parse_qs(self.rfile.read(length).decode()).items()}
        stage = self.path.strip("/")
        with LOCK:
            # A second click, or an old tab, must not repeat a step
            if stage in ANSWERS and stage == load_state()["stage"]:
                try:
                    ANSWERS[stage](fields)
                except SetupError as error:
                    MEMORY["error"] = str(error)
                except Exception as error:  # noqa: BLE001 - details in the log
                    print(repr(error), file=sys.stderr, flush=True)
                    MEMORY["error"] = "Something unexpected went wrong. Try again."
        return self.reply(303, "", Location="/")


def stop_when_idle():
    while time.time() - MEMORY["last_seen"] < IDLE_LIMIT or MEMORY["busy"]:
        time.sleep(60)
    run("docker", "rm", "-f", "konote-setup", check=False)
    os._exit(0)


def main():
    global DOMAIN, CODE
    DOMAIN, CODE = sys.argv[1], os.environ.pop("KONOTE_SETUP_CODE")
    unfinished = {"installing": install, "done": finish}.get(load_state()["stage"])
    if unfinished:
        in_background(unfinished)
    save_state()
    threading.Thread(target=stop_when_idle, daemon=True).start()
    ThreadingHTTPServer(("127.0.0.1", int(sys.argv[2])), Handler).serve_forever()


if __name__ == "__main__":
    main()

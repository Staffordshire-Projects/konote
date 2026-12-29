"""scripts/setup_page.py, the page that finishes a new installation. No Docker is needed here."""
import http.client
import importlib.util
import threading
from http.server import ThreadingHTTPServer
from pathlib import Path

import pytest
from cryptography.fernet import Fernet

SCRIPT = Path(__file__).parent.parent / "scripts" / "setup_page.py"
CODE = "c" * 32
COOKIE = {"Cookie": f"konote_setup={CODE}"}
SAME_SITE = {**COOKIE, "Origin": "https://konote.example.ca"}


@pytest.fixture
def setup(tmp_path, monkeypatch):
    spec = importlib.util.spec_from_file_location("setup_page", SCRIPT)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    module.ENV_FILE, module.STATE_FILE = tmp_path / ".env", tmp_path / ".setup.json"
    module.DOMAIN, module.CODE = "konote.example.ca", CODE
    monkeypatch.setattr(module, "run", lambda *a, **k: "v1.2.0\n")
    monkeypatch.setattr(module, "in_background", lambda work: None)
    return module


@pytest.fixture
def ask(setup):
    server = ThreadingHTTPServer(("127.0.0.1", 0), setup.Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()

    def request(method, path, body=None, headers=None):
        connection = http.client.HTTPConnection("127.0.0.1", server.server_port, timeout=10)
        connection.request(method, path, body, headers or {})
        response = connection.getresponse()
        text = response.read().decode()
        connection.close()
        return response, text

    yield request
    server.shutdown()
    server.server_close()


def test_only_the_private_link_opens_the_page(ask):
    assert ask("GET", "/")[0].status == 403
    assert ask("GET", "/status")[0].status == 403
    assert ask("GET", "/setup/" + "d" * 32)[0].status == 403
    assert ask("GET", "/", headers={"Cookie": "konote_setup=wrong"})[0].status == 403
    response, _ = ask("GET", "/setup/" + CODE)
    assert all(word in response.headers["Set-Cookie"] for word in (CODE, "HttpOnly", "Secure", "SameSite=Strict"))
    assert "Set up KoNote" in ask("GET", "/", headers=COOKIE)[1]


def test_answers_from_another_site_are_refused(ask, setup):
    body = "site=live&time_zone=America/Toronto"
    assert ask("POST", "/questions", body, {**COOKIE, "Origin": "https://bad.example"})[0].status == 403
    assert not setup.ENV_FILE.exists()


def test_questions_make_a_private_file_with_working_keys(ask, setup):
    ask("POST", "/questions", "site=live&time_zone=America/Regina", SAME_SITE)
    settings = setup.read_env()
    assert setup.ENV_FILE.stat().st_mode & 0o077 == 0
    Fernet(settings["FIELD_ENCRYPTION_KEY"])
    assert settings["DEMO_MODE"] == "false"
    assert settings["KONOTE_TIMEZONE"] == "America/Regina"
    assert settings["KONOTE_RELEASE"] == "v1.2.0"
    assert len({settings[k] for k in ("POSTGRES_PASSWORD", "AUDIT_POSTGRES_PASSWORD", "AUDIT_APP_DB_PASSWORD")}) == 3
    assert setup.load_state()["stage"] == "installing"
    # A second click keeps the keys
    ask("POST", "/questions", "site=demo&time_zone=America/Toronto", SAME_SITE)
    assert setup.read_env() == settings


def test_keys_must_be_typed_back(ask, setup):
    setup.write_private(setup.ENV_FILE, "FIELD_ENCRYPTION_KEY=aaaaabcdef=\nEMAIL_HASH_KEY=x\n")
    setup.save_state(stage="keys")
    # The page was restarted, so there is no backup key to compare with
    ask("POST", "/keys", "typed=abcdef&typed_backup=", SAME_SITE)
    assert setup.load_state()["stage"] == "keys"
    setup.MEMORY["backup_key"] = "AGE-SECRET-KEY-1XYZ789"
    ask("POST", "/keys", "typed=ABCDEF&typed_backup=XYZ789", SAME_SITE)
    assert setup.load_state()["stage"] == "keys"
    ask("POST", "/keys", "typed=abcdef%3D&typed_backup=xyz789", SAME_SITE)
    assert setup.load_state()["stage"] == "account"
    assert setup.MEMORY["backup_key"] == ""


def test_steps_cannot_be_jumped(ask, setup):
    ask("POST", "/copies", "skip=1", SAME_SITE)
    assert setup.load_state()["stage"] == "questions"


def test_messages_are_escaped(ask, setup):
    setup.MEMORY["error"] = "<script>alert(1)</script>"
    assert "<script>alert(1)" not in ask("GET", "/", headers=COOKIE)[1]

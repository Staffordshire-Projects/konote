"""scripts/update-konote.sh chooses a release safely. No Docker is needed here."""
import os
import shutil
import subprocess
from pathlib import Path

import pytest

SCRIPT = Path(__file__).parent.parent / "scripts" / "update-konote.sh"
pytestmark = pytest.mark.skipif(
    not all(shutil.which(tool) for tool in ("bash", "git", "flock")), reason="needs a Linux shell"
)


@pytest.fixture
def server(tmp_path):
    """A pretend installation. Returns (git, update)."""
    env = {
        "PATH": os.environ["PATH"], "HOME": str(tmp_path), "GIT_CONFIG_NOSYSTEM": "1",
        "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@example.org",
        "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@example.org",
    }
    source, site = tmp_path / "source", tmp_path / "site"

    def git(*args, where=source):
        subprocess.run(["git", *args], cwd=where, env=env, check=True, capture_output=True)

    def release(name):
        git("commit", "--allow-empty", "-m", name)
        git("tag", name)

    source.mkdir()
    git("init", "-b", "main")
    (source / "scripts").mkdir()
    shutil.copy(SCRIPT, source / "scripts")
    git("add", ".")
    git("commit", "-m", "start")
    git("clone", str(source), str(site))
    (site / ".env").write_text("DEMO_MODE=false\n")

    def update(*args):
        result = subprocess.run(
            ["bash", "scripts/update-konote.sh", *args], cwd=site, env=env, capture_output=True, text=True, timeout=30
        )
        return result.returncode, result.stdout

    git.release = release
    git.site = site
    return git, update


def test_no_release_yet(server):
    _, update = server
    code, text = update()
    assert code == 1
    assert "No numbered release" in text


def test_finds_newest_release_by_number(server):
    git, update = server
    git.release("v1.9.0")
    git.release("v1.10.0")
    git("tag", "v2.0.0-beta")
    code, text = update("--check")
    assert code == 0
    assert "Release v1.10.0 is available" in text


def test_pre_release_numbers_start_with_zero(server):
    git, update = server
    git.release("v0.9.0")
    git.release("v0.10.0")
    git("tag", "v0.11.0-beta.1")
    code, text = update("--check")
    assert code == 0
    assert "Release v0.10.0 is available" in text


def test_up_to_date(server):
    git, update = server
    git.release("v1.0.0")
    git("fetch", "--tags", where=git.site)
    git("checkout", "v1.0.0", where=git.site)
    (git.site / ".env").write_text("KONOTE_RELEASE=v1.0.0\n")
    code, text = update()
    assert (code, text.strip()) == (0, "KoNote is up to date (v1.0.0).")


@pytest.mark.parametrize("name, message", [("v1.0.0", "newer than v1.0.0"), ("v9.9.9", "no release called v9.9.9")])
def test_refuses_older_or_unknown_release(server, name, message):
    git, update = server
    git.release("v1.0.0")
    git.release("v1.1.0")
    git("pull", where=git.site)
    before = (git.site / ".env").read_text()
    code, text = update(name)
    assert code == 1
    assert message in text
    assert "Nothing was changed" in text
    assert (git.site / ".env").read_text() == before

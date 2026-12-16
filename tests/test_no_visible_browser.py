"""Guards for spec G1: nothing in the app can open a visible browser window.

The single exception is the explicit, user-initiated sign-in action
(``engine/signin.py``, plan item 3), which launches a visible persistent
context.  Every other app source — and in particular the download engine
(``engine/session.py``, ``engine/reader.py``) — must stay headless.
"""

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SKIP_DIRS = {"venv", ".venv", "dist", "build", "tests", ".git", ".superpowers",
             ".claude", ".agents", ".github", "docs", "__pycache__"}
RETIRED = ["browser.py", "orchestrator.py", "discoverer.py", "player.py",
           "network_monitor.py", "paginator.py"]

# The one source allowed to launch a visible browser: the dedicated sign-in
# module.  A run never does (spec G1); this whitelist must not grow.
ALLOW_HEADED = {"engine/signin.py"}


def _app_sources():
    for path in ROOT.rglob("*.py"):
        if not SKIP_DIRS.intersection(path.relative_to(ROOT).parts):
            yield path


def test_no_headed_launch_in_app_code():
    offenders = []
    pattern = re.compile(r"headless\s*=\s*False|launch_persistent_context|chromium\.launch\(")
    for path in _app_sources():
        rel = path.relative_to(ROOT).as_posix()
        if rel in ALLOW_HEADED:
            continue
        for n, line in enumerate(path.read_text(encoding="utf-8", errors="ignore").splitlines(), 1):
            if pattern.search(line):
                offenders.append(f"{path.relative_to(ROOT)}:{n}: {line.strip()}")
    assert offenders == []


def test_only_the_signin_module_may_launch_a_visible_browser():
    assert ALLOW_HEADED == {"engine/signin.py"}


def test_retired_modules_are_gone():
    assert [name for name in RETIRED if (ROOT / name).exists()] == []

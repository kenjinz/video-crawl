"""Redesign hygiene tests: licence, no-tkinter, pins, and copy rules (AC 35-37)."""

import os
import re
import subprocess

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def _repo_file(rel):
    return os.path.join(ROOT, rel)


def _read(rel):
    with open(_repo_file(rel), "r", encoding="utf-8") as fh:
        return fh.read()


def _tracked_py_files():
    # Tracked plus untracked-but-unignored Python files, so the new ui/ and
    # scripts/ modules are scanned too. Deleted files have no content to scan.
    out = subprocess.run(
        ["git", "ls-files", "--cached", "--others", "--exclude-standard", "-z"],
        cwd=ROOT, capture_output=True, text=True, check=True,
    ).stdout
    return [p for p in out.split("\0")
            if p and p.endswith(".py")
            and os.path.exists(os.path.join(ROOT, p))]


# ---------------------------------------------------------------------------
# AC 35 — no tkinter anywhere in tracked .py; legacy theme files gone
# ---------------------------------------------------------------------------

def test_ac35_no_py_imports_tkinter():
    import ast
    offenders = []
    for rel in _tracked_py_files():
        path = _repo_file(rel)
        try:
            with open(path, "r", encoding="utf-8", errors="ignore") as fh:
                tree = ast.parse(fh.read())
        except (SyntaxError, UnicodeDecodeError):
            continue
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    if alias.name == "tkinter" or alias.name.startswith("tkinter."):
                        offenders.append(f"{rel}:{node.lineno}")
            elif isinstance(node, ast.ImportFrom):
                if node.module == "tkinter" or (node.module or "").startswith("tkinter."):
                    offenders.append(f"{rel}:{node.lineno}")
    assert offenders == [], f"tkinter imported in: {offenders}"


def test_ac35_gui_theme_and_test_gone():
    assert not os.path.exists(_repo_file("gui_theme.py"))
    assert not os.path.exists(_repo_file("tests/test_gui_theme.py"))


def test_ac35_spec_excludes_tkinter():
    import ast
    spec = _read("VideoAutoDownloader.spec")
    tree = ast.parse(spec)
    exclude_strings = []
    for node in ast.walk(tree):
        if not isinstance(node, ast.Assign):
            continue
        if any(isinstance(t, ast.Name) and t.id == "_EXCLUDE" for t in node.targets):
            if isinstance(node.value, ast.List):
                for elt in node.value.elts:
                    if isinstance(elt, ast.Constant) and isinstance(elt.value, str):
                        exclude_strings.append(elt.value)
    assert "tkinter" in exclude_strings
    assert "_tkinter" in exclude_strings


# ---------------------------------------------------------------------------
# AC 36 — GPLv3 licence, README and release notes
# ---------------------------------------------------------------------------

def test_ac36_license_is_gplv3():
    lic = _read("LICENSE")
    assert "GNU GENERAL PUBLIC LICENSE" in lic
    assert "Version 3, 29 June 2007" in lic
    assert "Copyright (C) 2026 kenjinz" in lic


def test_ac36_readme_says_gplv3_and_mit_only_in_v010_note():
    readme = _read("README.md")
    assert "GPLv3" in readme
    # The v0.1.0 note may wrap across lines; normalise whitespace first.
    collapsed = " ".join(readme.split())
    assert re.findall(r"\bMIT\b", collapsed) == ["MIT"]
    assert ("Versions up to v0.1.0 were released under the MIT License."
            in collapsed)


def test_ac36_release_notes_say_gplv3():
    rn = _read(".github/RELEASE_NOTES_TEMPLATE.md")
    assert "GPLv3" in rn
    assert "(MIT)" not in rn


# ---------------------------------------------------------------------------
# AC 37 — dependency pins
# ---------------------------------------------------------------------------

def test_ac37_requirements_pin_qt_stack():
    req = _read("requirements.txt")
    assert "PySide6==6.10.3" in req
    assert "PySide6-Fluent-Widgets==1.11.3" in req
    assert "pytest-qt" in req
    # Forbidden packages must not be dependencies. Comments may mention them
    # (the file says "never install PyQt-Fluent-Widgets"), so only dependency
    # lines count.
    deps = [line.strip() for line in req.splitlines()
            if line.strip() and not line.strip().startswith("#")]
    for forbidden in ("PyQt-Fluent-Widgets", "PyQt5", "PyQt6"):
        for dep in deps:
            name = re.split(r"[<>=~!]", dep)[0].strip()
            assert name != forbidden, f"{forbidden} listed as a dependency"


# ---------------------------------------------------------------------------
# Source-level copy rules of AC 30 (legacy labels absent from the new UI)
# ---------------------------------------------------------------------------

_LEGACY_COPY = (r"\bDetails\b", r"\bStart download all\b",
                r"\bEnable pagination\b", r"\bRemove\b", r"\bBrowse\b")


def _ui_py_files():
    ui_dir = _repo_file("ui")
    files = ["app.py"]
    if os.path.isdir(ui_dir):
        files += [os.path.join("ui", f) for f in sorted(os.listdir(ui_dir))
                  if f.endswith(".py")]
    return files


def test_ac30_source_has_no_legacy_copy():
    offenders = []
    for rel in _ui_py_files():
        path = _repo_file(rel)
        if not os.path.exists(path):
            continue
        with open(path, "r", encoding="utf-8", errors="ignore") as fh:
            for lineno, line in enumerate(fh, 1):
                for pattern in _LEGACY_COPY:
                    if re.search(pattern, line):
                        offenders.append(f"{rel}:{lineno}: {pattern}")
    assert offenders == [], f"legacy copy in UI source: {offenders}"

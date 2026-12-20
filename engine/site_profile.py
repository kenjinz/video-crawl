"""Per-site sign-in profiles: origin keys, directories and exclusive use.

A site's dedicated profile is selected by its EXACT origin (scheme, host,
explicit port) so unrelated sites never share a profile: path, query and
fragment are ignored, and so is the legacy ``site_profiles`` selector whose
``default`` would conflate every site. Each enabled origin gets one
directory under the app's own data dir, named by a hash of the canonical
origin — never a raw URL path, never the user's everyday browser profile.

Config persistence is opt-in metadata only: the ``signin_origins`` list
holds the enabled canonical origins. No cookies, credentials or profile
paths are ever written to config. Disabling reuse keeps the local profile
on disk; nothing here deletes it.

Exclusive use: one Chromium process at a time may open a profile directory.
Both launchers (the visible sign-in window and the headless engine) take
the same cross-process :class:`ProfileLock` beside the directory before
opening Chromium, and hold it through actual closure.
"""

import copy
import hashlib
import ipaddress
import re
import unicodedata
from pathlib import Path
from typing import List, Optional
from urllib.parse import urlsplit

# The config list of origins whose saved sign-in may be reused. Empty by
# default: reuse is opt-in per site, never global.
CONFIG_ORIGIN_LIST_KEY = "signin_origins"

# The private per-run opt-in. Only ever written on the deep config copy a
# run's worker receives — never on the live config, never persisted.
RUNTIME_ORIGIN_KEY = "runtime_sign_in_origin"

_DEFAULT_PORTS = {"http": 80, "https": 443}

# Fixed safe child name under the profiles root: "site-" + hash prefix.
_CHILD_PREFIX = "site-"
_CHILD_HASH_LEN = 16

# The characters a DNS-style host may hold. Anything else — whitespace,
# backslashes (which a browser can reinterpret as path separators), percent
# signs, brackets — makes the URL unsafe as a profile key and is rejected.
_SAFE_HOST_RE = re.compile(r"^[A-Za-z0-9._-]+$")


class ProfileError(Exception):
    """A dedicated profile cannot be used; the message is user-facing."""


PROFILE_IN_USE_MESSAGE = (
    "The saved sign-in profile for this site is already in use — close the "
    "window or the download using it, then try again.")

PROFILE_DIR_FAILED_MESSAGE = (
    "The app's saved-profile directory could not be created or kept.")

SIGNIN_CONFIG_INCONSISTENT_MESSAGE = (
    "The saved sign-in setting for this run is inconsistent. Start the run again.")

# Tri-state rendered saved-sign-in probe result.
SIGNED_IN = "signed_in"
SIGNED_OUT = "signed_out"
UNVERIFIED = "unverified"

# The legacy shared profile escape hatch; a clean guest fallback clears it.
_USER_DATA_DIR_KEY = "chrome_user_data_dir"


# --------------------------------------------------------------------------- #
# Canonical origins (pure)
# --------------------------------------------------------------------------- #

def origin_key(url: str) -> str:
    """The exact, normalized origin of a validated absolute HTTP(S) URL.

    ``scheme://host[:port]``: scheme lowercased, IDNA host lowercased,
    IPv6 hosts validated and serialized in brackets, a default port
    dropped, an explicit non-default port kept, and path, query and
    fragment ignored. Raises ``ValueError`` for empty, credentialed,
    non-HTTP(S) URLs and for malformed hosts — whitespace, backslashes or
    other characters a browser could reinterpret — so a caller that
    already validated can never get an unsafe key by accident.
    """
    raw = (url or "").strip()
    if not raw:
        raise ValueError("a site URL is required")
    try:
        parts = urlsplit(raw)
    except ValueError as exc:
        raise ValueError("not a valid URL") from exc
    scheme = (parts.scheme or "").lower()
    if scheme not in ("http", "https"):
        raise ValueError("only http(s) URLs are supported")
    if parts.username is not None or parts.password is not None:
        raise ValueError("URLs with credentials are not supported")
    host = (parts.hostname or "").strip().rstrip(".")
    if not host:
        raise ValueError("the URL has no host")
    if ":" in host:
        # RFC 3986: a colon in the host means an IPv6 literal, which is
        # validated strictly and serialized bracketed, as browsers do.
        try:
            ipaddress.IPv6Address(host)
        except ValueError as exc:
            raise ValueError("the URL's host is not a valid address") from exc
        host = host.lower()
    elif host.isascii():
        if not _SAFE_HOST_RE.fullmatch(host):
            raise ValueError("the URL's host is not a valid name")
        try:
            host = host.encode("idna").decode("ascii").lower()
        except UnicodeError as exc:
            raise ValueError("the URL's host is not a valid name") from exc
    else:
        # A non-ASCII host must survive IDNA encoding; the codec rejects
        # whitespace, separators and control characters on its own.
        try:
            host = host.encode("idna").decode("ascii").lower()
        except UnicodeError as exc:
            raise ValueError("the URL's host is not a valid name") from exc
    try:
        port = parts.port
    except ValueError as exc:
        raise ValueError("the URL's port is not a valid number") from exc
    if port == 0:
        raise ValueError("the URL's port is not usable")
    if ":" in host:
        host_part = f"[{host}]"
        if port is not None and port != _DEFAULT_PORTS[scheme]:
            host_part += f":{port}"
    elif port is None or port == _DEFAULT_PORTS[scheme]:
        host_part = host
    else:
        host_part = f"{host}:{port}"
    return f"{scheme}://{host_part}"


def origin_host(origin: str) -> str:
    """The host (with any explicit port) of a canonical origin, or ""."""
    try:
        return urlsplit(origin_key(origin)).netloc
    except ValueError:
        return ""


def _hostname_of(origin: str) -> str:
    """The bare hostname of a canonical origin — no port, no brackets."""
    try:
        return urlsplit(origin_key(origin)).hostname or ""
    except ValueError:
        return ""


def _origin_or_none(url: str) -> str:
    """``origin_key`` as a ""-returning helper for lenient callers."""
    try:
        return origin_key(url)
    except ValueError:
        return ""


# --------------------------------------------------------------------------- #
# Profile directories (selection only — creation is Chromium's job)
# --------------------------------------------------------------------------- #

def profiles_root() -> Path:
    """The app-owned root for all dedicated site profiles."""
    import bootstrap  # lazy: keeps this module import-light for pure use
    return bootstrap.app_data_dir() / "profiles"


def profile_dir(url: str) -> Path:
    """The dedicated profile directory for one URL's origin.

    The child name is a fixed hash of the canonical origin, so no URL text
    ever reaches the file system and unrelated origins never collide. The
    path is computed only — the directory itself is created by the browser
    that uses it. Raises ``ValueError`` for an invalid URL and
    ``ProfileError`` when the profiles root resolves outside the app's own
    data directory, or the candidate resolves anywhere but its own
    canonical name under that root (an alias would let two origins share
    one profile).
    """
    root = profiles_root()
    digest = hashlib.sha256(origin_key(url).encode("utf-8")).hexdigest()
    candidate = root / f"{_CHILD_PREFIX}{digest[:_CHILD_HASH_LEN]}"
    import bootstrap  # lazy: the same source profiles_root() reads

    try:
        resolved, root_resolved = candidate.resolve(), root.resolve()
        app_root = bootstrap.app_data_dir().resolve()
    except OSError:
        return candidate
    if root_resolved.parent != app_root:
        raise ProfileError(PROFILE_DIR_FAILED_MESSAGE)
    if resolved.parent != root_resolved or resolved.name != candidate.name:
        raise ProfileError(PROFILE_DIR_FAILED_MESSAGE)
    return candidate


def runtime_origin(config: dict) -> str:
    """The origin this run opted into reusing, or "" for a public run.

    Only the private snapshot key counts; the persisted enabled-origins
    list alone never makes a run signed.
    """
    value = (config or {}).get(RUNTIME_ORIGIN_KEY) or ""
    return _origin_or_none(value) if isinstance(value, str) else ""


def signed_origin(config: dict, url: str = "") -> str:
    """The origin whose dedicated profile this run reuses, or "".

    A run is signed when the enabled-origins list contains its URL's
    origin — via the explicit ``url`` (direct construction) or via the
    private runtime origin a run's snapshot carries (the app's flows).
    """
    candidate = (url or "").strip() or runtime_origin(config)
    key = _origin_or_none(candidate)
    return key if key and key in enabled_origins(config) else ""


def has_runtime_opt_in(config: dict) -> bool:
    """True when the private runtime opt-in is explicitly present on a run."""
    if not isinstance(config, dict) or RUNTIME_ORIGIN_KEY not in config:
        return False
    value = config.get(RUNTIME_ORIGIN_KEY)
    if value is None:
        return False
    if isinstance(value, str) and not value.strip():
        return False
    return True


def validate_runtime_opt_in(config: dict, url: str = "") -> str:
    """The runtime origin, or ``ProfileError`` when the explicit opt-in is not
    consistent with the submitted URL and the enabled-origins list.

    A saved preference alone never reaches this check. A run that explicitly
    opted in must never silently fall back to the legacy shared profile.
    """
    if not has_runtime_opt_in(config):
        return ""
    value = (config or {}).get(RUNTIME_ORIGIN_KEY)
    try:
        if not isinstance(value, str):
            raise ValueError("the runtime origin is not a string")
        opt_in = origin_key(value)
        if url and str(url).strip():
            expected = origin_key(url)
            if expected != opt_in:
                raise ValueError("the runtime origin does not match the URL")
        if opt_in not in enabled_origins(config):
            raise ValueError("the origin is not enabled")
        return opt_in
    except ValueError as exc:
        raise ProfileError(SIGNIN_CONFIG_INCONSISTENT_MESSAGE) from exc


def resolve_signed_origin(config: dict, url: str = "") -> str:
    """The dedicated profile origin for an engine run, failing closed.

    An explicit runtime opt-in is validated (it must match the URL and be
    enabled); without one, direct construction keeps the explicit-URL
    behavior of :func:`signed_origin`.
    """
    if has_runtime_opt_in(config):
        return validate_runtime_opt_in(config, url)
    return signed_origin(config, url)


def guest_config(config: dict) -> dict:
    """A deep-copied public snapshot with every saved profile disabled.

    The original snapshot is never mutated: the runtime origin, saved
    origins and legacy shared profile dir are removed on the copy only, so
    an explicitly approved guest run opens a fresh nonpersistent profile.
    """
    guest = copy.deepcopy(config)
    guest.pop(RUNTIME_ORIGIN_KEY, None)
    guest[CONFIG_ORIGIN_LIST_KEY] = []
    guest[_USER_DATA_DIR_KEY] = ""
    return guest


def log_safe_url(url: str) -> str:
    """The canonical origin of a URL — never the raw URL.

    For signed-job logging: query, fragment, credentials and a tokenized
    path never ride along, and an unusable URL becomes fixed text.
    """
    try:
        return origin_key(url)
    except ValueError:
        return "<not a valid URL>"


# --------------------------------------------------------------------------- #
# The enabled-origins list (opt-in metadata only)
# --------------------------------------------------------------------------- #

def enabled_origins(config: dict) -> List[str]:
    """The canonical enabled origins; malformed entries are dropped."""
    value = (config or {}).get(CONFIG_ORIGIN_LIST_KEY)
    origins: List[str] = []
    if not isinstance(value, list):
        return origins
    for entry in value:
        if not isinstance(entry, str):
            continue
        key = _origin_or_none(entry)
        if key and key not in origins:
            origins.append(key)
    return origins


def is_enabled(config: dict, url: str) -> bool:
    """True when the URL's origin may reuse its saved sign-in."""
    key = _origin_or_none(url)
    return bool(key) and key in enabled_origins(config)


def set_origin_enabled(config: dict, url: str, enabled: bool) -> bool:
    """Add or remove the URL's origin in the enabled list; True on change.

    Enabling an already-enabled origin is a no-op (False). Disabling reuse
    never touches the local profile directory — the saved sign-in stays on
    the machine, ready when reuse is ticked again.
    """
    key = origin_key(url)
    origins = enabled_origins(config)
    if enabled:
        if key in origins:
            return False
        origins.append(key)
    else:
        if key not in origins:
            return False
        origins = [o for o in origins if o != key]
    config[CONFIG_ORIGIN_LIST_KEY] = origins
    return True


# --------------------------------------------------------------------------- #
# Scoped cookie export (pure filter; the jar already applied URL rules)
# --------------------------------------------------------------------------- #

def cookies_bound_to_origin(cookies: List[dict], origin: str) -> List[dict]:
    """Keep only cookies whose domain belongs to the origin's site.

    The browser query for the actual target URL has already enforced the
    jar's domain/path/secure rules, so this bound only drops what the
    jar accepted for unrelated hosts — a login provider's SSO cookies,
    for instance. Cookie domains never carry ports, so the comparison
    uses the bare hostname; the origin (with its port) still selects the
    export's target. A leading-dot domain cookie applies to its whole
    subtree, so it stays when the origin host is the domain itself or
    any descendant of it; a host-only cookie stays for the exact host or
    one of its subdomains (a media CDN on the same site), and stays
    host-only downstream.
    """
    host = _hostname_of(origin)
    if not host:
        return []
    kept: List[dict] = []
    for cookie in cookies or []:
        if not isinstance(cookie, dict):
            continue
        domain = str(cookie.get("domain") or "").lower()
        if not domain:
            continue
        if domain.startswith("."):
            base = domain.lstrip(".")
            if base == host or host.endswith("." + base):
                kept.append(cookie)
        elif domain == host or domain.endswith("." + host):
            kept.append(cookie)
    return kept


# --------------------------------------------------------------------------- #
# Login-wall evidence (pure: a rendered PageResult in, a bool out)
# --------------------------------------------------------------------------- #

# Full path segments that name a login page ("login.php" and friends count
# via the extension strip below; "author" is not "auth" — whole segments only).
_LOGIN_SEGMENTS = frozenset({
    "login", "signin", "sign-in", "log-in", "logon",
    "auth", "authentication", "session",
})

# A login wall replaces the expected content: the page is a password form
# with almost nothing else. Real listing and video pages have far more
# links and images than this even in their emptiest states.
_DOMINANT_MAX_IMAGES = 2
_DOMINANT_MAX_LINKS = 8


def _login_path(url: str) -> bool:
    """True when the URL's own path lands on a named login page."""
    parts = urlsplit(url or "")
    segments = [s.lower() for s in parts.path.split("/") if s]
    for segment in segments:
        if segment in _LOGIN_SEGMENTS:
            return True
        if segment.split(".")[0] in _LOGIN_SEGMENTS:
            return True
    return False


def _visible(tag) -> bool:
    """False when the element is inside markup a browser never shows."""
    style = (tag.get("style") or "").replace(" ", "").lower()
    if "display:none" in style or "visibility:hidden" in style:
        return False
    if tag.has_attr("hidden"):
        return False
    parent = tag.parent
    return parent is None or _visible(parent)


def _visible_password_inputs(soup) -> list:
    """Password fields the browser would actually render."""
    out = []
    for tag in soup.find_all("input", attrs={"type": "password"}):
        if _visible(tag):
            out.append(tag)
    return out


def _password_form_replaces_content(soup) -> bool:
    """True when the page shows a password form and nothing that plays.

    Content beats a bare password form: a page with playable media markup
    — generic video, source or player-frame tags, no site-specific
    selectors — is not a login wall, whatever hidden or small login
    markup it also carries.
    """
    if soup.find_all(["video", "source", "iframe"]):
        return False
    return (len(soup.find_all("img")) <= _DOMINANT_MAX_IMAGES
            and len(soup.find_all("a", href=True)) <= _DOMINANT_MAX_LINKS)


def _has_explicit_login_form(page) -> bool:
    """True only for rendered password-form login evidence (no bare status)."""
    from bs4 import BeautifulSoup  # lazy: keeps importing this module cheap

    html = getattr(page, "raw_html", "") or getattr(page, "html", "") or ""
    if not html:
        return False
    soup = BeautifulSoup(html, "html.parser")
    for hidden in soup.find_all(["template", "noscript"]):
        hidden.decompose()
    if not _visible_password_inputs(soup):
        return False
    if _login_path(getattr(page, "url", "")):
        return True
    return _password_form_replaces_content(soup)


def is_sign_in_wall(page) -> bool:
    """Strong login evidence only; anything weaker is not a wall.

    Counts: HTTP 401; a clear login redirect with a visible password form;
    a dominant password form replacing the expected content — where
    playable-media markup counts as the expected content and suppresses
    the claim. Incidental header "Sign in" links, hidden forms (hidden
    attribute or inline CSS), bare 403s, empty listings and generic
    extraction errors are deliberately ignored — a wrong claim would
    stop a healthy run.
    """
    status = getattr(page, "status_code", None) or 0
    if status == 401:
        return True
    return _has_explicit_login_form(page)


# --------------------------------------------------------------------------- #
# Positive rendered sign-in evidence (pure classifier)
# --------------------------------------------------------------------------- #

_LOGOUT_LABELS = frozenset({
    "log out", "logout", "log off", "logoff",
    "sign out", "signout", "sign off", "signoff",
})
_LABEL_SEPARATORS_RE = re.compile(r"[_\-\u2010-\u2015]+")
_LABEL_EDGE_RE = re.compile(r"^[^a-z0-9]+|[^a-z0-9]+$")


def normalize_accessible_label(text: str) -> str:
    """Normalize an accessible label the same way the browser predicate does."""
    value = unicodedata.normalize("NFKC", str(text or "")).casefold()
    value = _LABEL_SEPARATORS_RE.sub(" ", value)
    value = re.sub(r"\s+", " ", value).strip()
    return _LABEL_EDGE_RE.sub("", value)


def is_logout_label(label: str) -> bool:
    """True for an explicit normalized logout/sign-out label only."""
    return normalize_accessible_label(label) in _LOGOUT_LABELS


def has_positive_signin_evidence(rendered_evidence) -> bool:
    """True only for positive rendered logout-control evidence.

    The browser predicate returns a mapping with ``visible_logout=True``
    (visible control) or ``logout_control=True`` (bounded collapsed account
    disclosure); a plain bool is also accepted for pure classifier callers.
    """
    if rendered_evidence is True:
        return True
    if isinstance(rendered_evidence, dict):
        return (rendered_evidence.get("visible_logout") is True
                or rendered_evidence.get("logout_control") is True)
    return False


def classify_signin_status(page, origin: str, *, rendered_evidence=None) -> str:
    """Classify a rendered listing page as signed_in / signed_out / unverified.

    Wall evidence wins. Signed in requires a successful, nonempty 2xx
    response on the expected origin with the final navigation URL matching
    the page, plus positive rendered logout-control evidence. Everything
    else is unverified.
    """
    try:
        expected = origin_key(origin)
    except ValueError:
        return UNVERIFIED
    if page is None:
        return UNVERIFIED
    try:
        page_origin = origin_key(getattr(page, "url", "") or "")
    except ValueError:
        page_origin = ""
    same_origin = page_origin == expected
    if same_origin:
        # Strong wall evidence on the signed origin has precedence over any
        # positive header markup.
        if is_sign_in_wall(page):
            return SIGNED_OUT
    else:
        # A foreign origin's bare HTTP 401 is not evidence about this sign-in;
        # only a genuine explicit rendered login form can still be a wall.
        if _has_explicit_login_form(page):
            return SIGNED_OUT
        return UNVERIFIED
    if not getattr(page, "success", False):
        return UNVERIFIED
    status = getattr(page, "status_code", None)
    if not isinstance(status, int) or isinstance(status, bool):
        return UNVERIFIED
    if not (200 <= status < 300):
        return UNVERIFIED
    try:
        if origin_key(getattr(page, "url", "") or "") != expected:
            return UNVERIFIED
    except ValueError:
        return UNVERIFIED
    html = getattr(page, "raw_html", "") or getattr(page, "html", "") or ""
    if not html.strip():
        return UNVERIFIED
    if has_positive_signin_evidence(rendered_evidence):
        return SIGNED_IN
    return UNVERIFIED


# --------------------------------------------------------------------------- #
# Exclusive use: the cross-process profile lock
# --------------------------------------------------------------------------- #

class ProfileLock:
    """Nonblocking exclusive-use lock for one profile directory.

    A QLockFile beside the directory, taken by both launchers (the visible
    sign-in window and the headless engine) before Chromium opens, so the
    same profile is never in two browser processes at once — also across
    app instances. Time-only stale eviction is disabled, so a long,
    user-paced sign-in session can never have its lock stolen; the OS and
    the dead-owner check still release locks of crashed processes. This
    app never removes a lock file by hand and never kills other processes.
    """

    def __init__(self, directory):
        import os

        self._path = Path(f"{os.fspath(directory)}.lock")
        self._lock = None

    def try_lock(self) -> bool:
        """Take the lock without waiting; False when another owner holds it.

        Raises ``OSError`` when the profiles directory cannot be created.
        """
        from PySide6.QtCore import QLockFile  # lazy: module stays Qt-free

        self._path.parent.mkdir(parents=True, exist_ok=True)
        lock = QLockFile(str(self._path))
        lock.setStaleLockTime(0)
        if not lock.tryLock(0):
            return False
        self._lock = lock
        return True

    def unlock(self) -> None:
        """Release the lock; safe to call when it was never taken."""
        lock, self._lock = self._lock, None
        if lock is not None:
            lock.unlock()

    def __enter__(self) -> "ProfileLock":
        if not self.try_lock():
            raise ProfileError(PROFILE_IN_USE_MESSAGE)
        return self

    def __exit__(self, *exc) -> bool:
        self.unlock()
        return False


def profile_lock(directory) -> ProfileLock:
    """The lock object for one profile directory (both launchers' key)."""
    return ProfileLock(directory)

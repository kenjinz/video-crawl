"""Turn a video's own title into a safe, unique Windows file name."""

import re

_SEPARATORS = ("–", "—", "-", "|")
# Characters Windows forbids in file names, plus control characters.
_ILLEGAL_RE = re.compile(r'[\\/:*?"<>|\x00-\x1f]')
_SPACES_RE = re.compile(r"\s+")
_MAX_STEM = 150


def clean_title(title: str, site_name: str = "") -> str:
    """Trim ``title`` and drop a trailing `` - Site`` when Site is the site name."""
    text = _SPACES_RE.sub(" ", title or "").strip()
    site = (site_name or "").strip()
    if not site:
        return text
    for sep in _SEPARATORS:
        suffix = f" {sep} {site}"
        if text.lower().endswith(suffix.lower()):
            return text[: -len(suffix)].strip()
    return text


def title_to_stem(title: str) -> str:
    """A file-name stem for ``title``: legal on Windows, at most 150 chars."""
    stem = _ILLEGAL_RE.sub(lambda m: " " if m.group().isspace() else "", title or "")
    stem = _SPACES_RE.sub(" ", stem).strip().rstrip(". ")
    return stem[:_MAX_STEM].rstrip(". ") or "video"


def title_to_filename(title: str, ext: str = "mp4") -> str:
    """A file name for ``title``: legal on Windows, stem at most 150 chars."""
    return f"{title_to_stem(title)}.{ext}"


class NameAllocator:
    """Hands out ``stem``, ``stem (2)``, ``stem (3)``… within one run."""

    def __init__(self) -> None:
        self._seen: dict[str, int] = {}

    def allocate(self, stem: str) -> str:
        key = stem.casefold()
        count = self._seen.get(key, 0) + 1
        self._seen[key] = count
        return stem if count == 1 else f"{stem} ({count})"
